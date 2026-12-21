"""
app/shopify_api.py — Cliente de integración directa con Shopify Admin REST API (2024-01).
Gestiona sincronización de:
1. Cupones / Reglas de descuento (PriceRules + DiscountCodes).
2. Clientes (Customers) al registrarse en Club Siyash.
"""

import os
import re
import html
import json
import secrets
import logging
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from werkzeug.security import generate_password_hash

logger = logging.getLogger('siyash.shopify')


def get_shopify_credentials(db=None):
    """
    Obtiene el dominio de la tienda y el token de acceso para la Shopify Admin API.
    Prioriza la tabla settings, con fallback a variables de entorno.
    """
    shop = None
    token = None

    if db:
        try:
            cur = db.cursor(dictionary=True)
            cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'shopify_shop'")
            r_shop = cur.fetchone()
            if r_shop and r_shop.get('setting_value'):
                shop = r_shop['setting_value']

            cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'shopify_access_token'")
            r_token = cur.fetchone()
            if r_token and r_token.get('setting_value'):
                token = r_token['setting_value']
        except Exception as e:
            logger.warning(f"Error consultando credenciales Shopify en DB: {e}")

    if not shop:
        shop = os.environ.get('SHOPIFY_SHOP', 'dcw11w-0p.myshopify.com')
    if not token:
        token = os.environ.get('SHOPIFY_ACCESS_TOKEN', '')

    shop = shop.replace('https://', '').replace('http://', '').strip('/')
    if not shop:
        shop = 'dcw11w-0p.myshopify.com'

    return shop, token


def _shopify_request(shop, token, method, path, payload=None, timeout=8):
    """
    Ejecuta un request HTTP autenticado a la Admin REST API de Shopify.
    """
    url = f"https://{shop}/admin/api/2024-01/{path.lstrip('/')}"
    headers = {
        "X-Shopify-Access-Token": token,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Siyash-Perfumeria/1.0"
    }

    data = None
    if payload is not None:
        data = json.dumps(payload).encode('utf-8')

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = resp.getcode()
            body_bytes = resp.read()
            body_json = json.loads(body_bytes.decode('utf-8')) if body_bytes else {}
            return True, status_code, body_json, None
    except urllib.error.HTTPError as e:
        error_body = ""
        try:
            error_body = e.read().decode('utf-8')
            parsed = json.loads(error_body)
            error_msg = parsed.get('errors') or error_body
        except Exception:
            error_msg = error_body or str(e)
        logger.warning(f"Shopify API HTTPError {e.code} en {method} {path}: {error_msg}")
        return False, e.code, {}, error_msg
    except Exception as e:
        logger.warning(f"Shopify API Exception en {method} {path}: {e}")
        return False, 0, {}, str(e)


def _shopify_graphql(shop, token, query, variables=None, timeout=10):
    """
    Ejecuta una consulta o mutación GraphQL autenticada contra la Shopify Admin API.
    """
    url = f"https://{shop}/admin/api/2024-01/graphql.json"
    headers = {
        "X-Shopify-Access-Token": token,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Siyash-Perfumeria/1.0"
    }
    payload = {"query": query}
    if variables is not None:
        payload["variables"] = variables

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode('utf-8'),
        headers=headers,
        method='POST'
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = resp.getcode()
            body_json = json.loads(resp.read().decode('utf-8'))
            if not isinstance(body_json, dict):
                return False, status_code, {}, "Unexpected GraphQL response format"
            if body_json.get('errors'):
                return False, status_code, body_json, str(body_json['errors'])
            return True, status_code, body_json.get('data') or {}, None
    except urllib.error.HTTPError as e:
        error_body = ""
        try:
            error_body = e.read().decode('utf-8')
        except Exception:
            error_body = str(e)
        logger.warning(f"Shopify GraphQL HTTPError {e.code}: {error_body}")
        return False, e.code, {}, error_body
    except Exception as e:
        logger.warning(f"Shopify GraphQL Exception: {e}")
        return False, 0, {}, str(e)


def sync_coupon_to_shopify(coupon, db=None):
    """
    Sincroniza un cupón de Siyash con el motor de descuentos de Shopify (PriceRule + DiscountCode).
    coupon: dict o Row con [id, codigo, tipo, valor, minimo_compra, limite_usos, valido_hasta, is_active, shopify_price_rule_id]
    Retorna: (ok: bool, price_rule_id: str, discount_code_id: str, error_msg: str)
    """
    shop, token = get_shopify_credentials(db)
    if not token:
        return False, None, None, "No se encontró el Shopify Access Token en la configuración."

    codigo = str(coupon.get('codigo') or '').strip().upper()
    if not codigo:
        return False, None, None, "Código de cupón inválido."

    tipo = coupon.get('tipo', 'porcentaje')
    try:
        valor = int(coupon.get('valor', 0))
    except (ValueError, TypeError):
        valor = 0

    try:
        minimo_compra = int(coupon.get('minimo_compra', 0) or 0)
    except (ValueError, TypeError):
        minimo_compra = 0

    limite_usos = coupon.get('limite_usos')
    valido_hasta = coupon.get('valido_hasta')
    is_active = bool(coupon.get('is_active', 1))
    price_rule_id = coupon.get('shopify_price_rule_id')
    discount_code_id = coupon.get('shopify_discount_code_id')

    # Si el cupón fue desactivado y tiene price_rule en Shopify, lo eliminamos
    if not is_active:
        if price_rule_id:
            delete_coupon_from_shopify(price_rule_id, db=db)
            if db and coupon.get('id'):
                try:
                    cur = db.cursor()
                    cur.execute(
                        "UPDATE coupons SET shopify_price_rule_id = NULL, shopify_discount_code_id = NULL WHERE id = %s",
                        [coupon['id']]
                    )
                    if hasattr(db, 'commit'):
                        db.commit()
                except Exception:
                    pass
        return True, None, None, "Cupón desactivado y removido de Shopify."

    # En Shopify los descuentos son valores negativos
    value_type = "percentage" if tipo == 'porcentaje' else "fixed_amount"
    value_str = f"-{valor}.0"

    price_rule_payload = {
        "price_rule": {
            "title": codigo,
            "target_type": "line_item",
            "target_selection": "all",
            "allocation_method": "across",
            "value_type": value_type,
            "value": value_str,
            "customer_selection": "all",
            "starts_at": datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ'),
        }
    }

    if limite_usos and int(limite_usos) > 0:
        price_rule_payload["price_rule"]["usage_limit"] = int(limite_usos)

    if minimo_compra and minimo_compra > 0:
        price_rule_payload["price_rule"]["prerequisite_subtotal_range"] = {
            "greater_than_or_equal_to": str(minimo_compra)
        }

    if valido_hasta:
        if isinstance(valido_hasta, str):
            try:
                ends_dt = datetime.strptime(
                    valido_hasta[:19],
                    '%Y-%m-%d %H:%M:%S' if ' ' in valido_hasta else '%Y-%m-%dT%H:%M:%S'
                )
                price_rule_payload["price_rule"]["ends_at"] = ends_dt.strftime('%Y-%m-%dT%H:%M:%SZ')
            except Exception:
                pass
        elif hasattr(valido_hasta, 'strftime'):
            price_rule_payload["price_rule"]["ends_at"] = valido_hasta.strftime('%Y-%m-%dT%H:%M:%SZ')

    # 1. Intentar actualizar si ya existe PriceRule
    if price_rule_id:
        ok_put, status, res_put, err_put = _shopify_request(
            shop, token, 'PUT', f'price_rules/{price_rule_id}.json', price_rule_payload
        )
        if ok_put:
            return True, str(price_rule_id), str(discount_code_id or ''), None
        # Si dio 404, fue borrado en Shopify, pasamos a crear uno nuevo
        if status != 404:
            return False, None, None, f"Error actualizando regla en Shopify: {err_put}"

    # 2. Crear nuevo PriceRule
    ok_post, status, res_post, err_post = _shopify_request(
        shop, token, 'POST', 'price_rules.json', price_rule_payload
    )
    if not ok_post:
        return False, None, None, f"Error creando regla de descuento en Shopify: {err_post}"

    new_rule_id = str(res_post.get('price_rule', {}).get('id', ''))
    if not new_rule_id:
        return False, None, None, "Shopify no retornó ID de regla de precio."

    # 3. Crear el código de descuento asociado
    code_payload = {
        "discount_code": {
            "code": codigo
        }
    }
    ok_code, status_code, res_code, err_code = _shopify_request(
        shop, token, 'POST', f'price_rules/{new_rule_id}/discount_codes.json', code_payload
    )

    new_code_id = ""
    if ok_code:
        new_code_id = str(res_code.get('discount_code', {}).get('id', ''))
    else:
        # Si falló la creación del código, eliminar la price rule huérfana
        delete_coupon_from_shopify(new_rule_id, db=db)
        return False, None, None, f"Error creando código '{codigo}' en Shopify: {err_code}"

    # 4. Guardar en MySQL
    if db and coupon.get('id'):
        try:
            cur = db.cursor()
            cur.execute(
                "UPDATE coupons SET shopify_price_rule_id = %s, shopify_discount_code_id = %s WHERE id = %s",
                [new_rule_id, new_code_id, coupon['id']]
            )
            if hasattr(db, 'commit'):
                db.commit()
        except Exception as e:
            logger.warning(f"Error guardando IDs de Shopify en coupons: {e}")

    return True, new_rule_id, new_code_id, None


def delete_coupon_from_shopify(price_rule_id, db=None):
    """
    Elimina una PriceRule y sus códigos asociados en Shopify.
    """
    if not price_rule_id:
        return True, None
    shop, token = get_shopify_credentials(db)
    if not token:
        return False, "Sin token"
    ok, status, _, err = _shopify_request(shop, token, 'DELETE', f'price_rules/{price_rule_id}.json')
    return ok, err


def sync_customer_to_shopify(customer_data, db=None):
    """
    Sincroniza un cliente registrado en Siyash con la base de clientes de Shopify.
    customer_data: dict con [id, nombre, email, telefono]
    Retorna: (ok: bool, shopify_customer_id: str, error_msg: str)
    """
    shop, token = get_shopify_credentials(db)
    if not token:
        return False, None, "No se encontró el Shopify Access Token."

    email = str(customer_data.get('email') or '').strip().lower()
    if not email:
        return False, None, "Email obligatorio."

    nombre = str(customer_data.get('nombre') or '').strip()
    parts = nombre.split()
    first_name = parts[0] if parts else "Cliente"
    last_name = " ".join(parts[1:]) if len(parts) > 1 else "Siyash"

    # Formateo de teléfono chileno para cumplir validación E.164 de Shopify
    raw_phone = str(customer_data.get('telefono') or '').strip().replace(' ', '').replace('-', '')
    phone_formatted = None
    if raw_phone:
        if raw_phone.startswith('+'):
            phone_formatted = raw_phone
        elif raw_phone.startswith('56'):
            phone_formatted = f"+{raw_phone}"
        elif len(raw_phone) == 9 and raw_phone.startswith('9'):
            phone_formatted = f"+56{raw_phone}"

    customer_payload = {
        "customer": {
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
            "verified_email": True,
            "tags": "club-siyash, web",
            "send_email_welcome": False
        }
    }
    if phone_formatted:
        customer_payload["customer"]["phone"] = phone_formatted

    # 1. Intentar POST nuevo cliente
    ok_post, status, res_post, err_post = _shopify_request(
        shop, token, 'POST', 'customers.json', customer_payload
    )

    shopify_cust_id = None
    if ok_post:
        shopify_cust_id = str(res_post.get('customer', {}).get('id', ''))
    elif status == 422:
        # Si falló por formato de teléfono, reintentar sin teléfono
        if "phone" in str(err_post).lower():
            customer_payload["customer"].pop("phone", None)
            ok_retry, status_retry, res_retry, err_retry = _shopify_request(
                shop, token, 'POST', 'customers.json', customer_payload
            )
            if ok_retry:
                shopify_cust_id = str(res_retry.get('customer', {}).get('id', ''))

        # Si el cliente ya existía en Shopify con ese email, recuperamos su ID mediante búsqueda
        if not shopify_cust_id:
            query = urllib.parse.quote(f"email:{email}")
            ok_search, _, res_search, _ = _shopify_request(
                shop, token, 'GET', f'customers/search.json?query={query}'
            )
            if ok_search and res_search.get('customers'):
                found = res_search['customers'][0]
                shopify_cust_id = str(found.get('id', ''))

    if shopify_cust_id and db and customer_data.get('id'):
        try:
            cur = db.cursor()
            cur.execute(
                "UPDATE customers SET shopify_customer_id = %s WHERE id = %s",
                [shopify_cust_id, customer_data['id']]
            )
            if hasattr(db, 'commit'):
                db.commit()
        except Exception as e:
            logger.warning(f"Error guardando shopify_customer_id: {e}")

    if shopify_cust_id:
        return True, shopify_cust_id, None
    return False, None, f"No se pudo sincronizar el cliente con Shopify: {err_post}"


def sync_product_to_shopify(p, db=None):
    """
    Sincroniza un producto individual de Siyash con Shopify:
    - Título, Vendor (marca), Product Type: 'Perfume'
    - Tags (marca, género, familia olfativa, formato)
    - Descripción enriquecida en HTML
    - Imagen (URL de alta resolución)
    - Variante con SKU, Barcode (EAN) y Precio de venta
    - Metacampos oficiales:
        * facts.ean: Código EAN-13 universal
        * custom.ean: Código EAN-13 (fallback)
        * custom.aroma_family: Familia olfativa
        * custom.concentracion: Concentración / Formato (EDP, EDT, etc.)
    Retorna: (ok: bool, shopify_product_id: str, shopify_variant_id: str, error_msg: str)
    """
    shop, token = get_shopify_credentials(db)
    if not token:
        return False, None, None, "No se encontró el Shopify Access Token en la configuración."

    sku = str(p.get('sku') or '').strip()
    if not sku:
        return False, None, None, "El producto no tiene SKU válido."

    ean = str(p.get('ean') or '').strip()
    title = str(p.get('nombre') or sku).strip()
    vendor = str(p.get('linea') or 'Siyash').strip()
    formato = str(p.get('formato') or '').strip()
    aroma_family = str(p.get('aroma_family') or '').strip()
    genero = str(p.get('genero') or '').strip()
    try:
        precio = int(p.get('precio_venta') or 0)
    except (ValueError, TypeError):
        precio = 0

    image_url = str(p.get('imagen') or '').strip()
    shopify_prod_id = p.get('shopify_product_id')
    shopify_var_id = p.get('shopify_variant_id')

    # Tags para colecciones y filtros automáticos en Shopify
    tag_list = ["perfumeria", "siyash"]
    if genero:
        tag_list.append(genero)
    if aroma_family:
        tag_list.append(aroma_family)
    if formato:
        tag_list.append(formato)
    if vendor and vendor.lower() != 'siyash':
        tag_list.append(vendor)

    # Variante nativa (el barcode nativo de Shopify es para el EAN/GTIN)
    clean_ean = re.sub(r'[^0-9]', '', ean)
    variant_data = {
        "sku": sku,
        "price": str(precio),
        "requires_shipping": True,
        "taxable": True
    }
    if clean_ean:
        variant_data["barcode"] = clean_ean
    elif ean:
        variant_data["barcode"] = ean

    if shopify_var_id:
        try:
            variant_data["id"] = int(shopify_var_id)
        except (ValueError, TypeError):
            pass

    # Metacampos homologados con las definiciones de Shopify
    metafields = []
    # facts.ean requiere estándar numérico GTIN (8, 12, 13 o 14 dígitos)
    if clean_ean and len(clean_ean) in (8, 12, 13, 14):
        metafields.append({
            "namespace": "facts",
            "key": "ean",
            "value": clean_ean,
            "type": "single_line_text_field"
        })

    if aroma_family:
        metafields.append({
            "namespace": "custom",
            "key": "aroma_family",
            "value": str(aroma_family)[:200],
            "type": "single_line_text_field"
        })
    if formato:
        metafields.append({
            "namespace": "custom",
            "key": "concentracion",
            "value": str(formato)[:200],
            "type": "single_line_text_field"
        })

    # Descripción HTML enriquecida
    desc_html = f"<p><strong>{title}</strong> original de la casa <strong>{vendor}</strong>.</p>"
    if formato:
        desc_html += f"<p><strong>Concentración / Formato:</strong> {formato}</p>"
    if aroma_family:
        desc_html += f"<p><strong>Familia Olfativa:</strong> {aroma_family}</p>"
    if p.get('aromas'):
        desc_html += f"<p><strong>Notas Aromáticas:</strong> {p['aromas']}</p>"
    desc_html += "<p><em>Garantía Siyash: 100% original, importación directa.</em></p>"

    # 1. Si ya tiene shopify_product_id, intentar actualizar vía PUT
    if shopify_prod_id:
        put_payload = {
            "product": {
                "id": int(shopify_prod_id),
                "title": title,
                "vendor": vendor,
                "product_type": "Perfume",
                "body_html": desc_html,
                "tags": ", ".join(tag_list),
                "variants": [variant_data]
            }
        }
        if metafields:
            put_payload["product"]["metafields"] = metafields

        ok_put, status, res_put, err_put = _shopify_request(
            shop, token, 'PUT', f'products/{shopify_prod_id}.json', put_payload
        )
        # Si falló por formato de metacampos, reintentar actualización sin metacampos
        if not ok_put and metafields and ("value" in str(err_put).lower() or "metafield" in str(err_put).lower()):
            put_payload["product"].pop("metafields", None)
            ok_put, status, res_put, err_put = _shopify_request(
                shop, token, 'PUT', f'products/{shopify_prod_id}.json', put_payload
            )

        if ok_put:
            res_prod = res_put.get('product', {})
            vars_list = res_prod.get('variants', [])
            ret_var_id = str(vars_list[0].get('id', '')) if vars_list else str(shopify_var_id or '')
            _save_product_shopify_ids(db, sku, str(shopify_prod_id), ret_var_id)
            return True, str(shopify_prod_id), ret_var_id, None
        
        # Si no fue 404, reportar error; si fue 404, se continúa a crear uno nuevo
        if status != 404:
            return False, None, None, f"Error actualizando en Shopify: {err_put}"

    # 2. Crear producto nuevo vía POST
    post_payload = {
        "product": {
            "title": title,
            "vendor": vendor,
            "product_type": "Perfume",
            "body_html": desc_html,
            "tags": ", ".join(tag_list),
            "status": "active",
            "published_scope": "global",
            "variants": [variant_data]
        }
    }
    if metafields:
        post_payload["product"]["metafields"] = metafields
    if image_url and image_url.startswith('http'):
        post_payload["product"]["images"] = [{"src": image_url}]

    ok_post, status, res_post, err_post = _shopify_request(
        shop, token, 'POST', 'products.json', post_payload
    )

    # Reintento de resiliencia: si un metacampo específico falló en validación, reintentar creación limpia sin metacampos
    if not ok_post and metafields and ("value" in str(err_post).lower() or "metafield" in str(err_post).lower()):
        post_payload["product"].pop("metafields", None)
        ok_post, status, res_post, err_post = _shopify_request(
            shop, token, 'POST', 'products.json', post_payload
        )

    if not ok_post:
        return False, None, None, f"Error creando producto en Shopify: {err_post}"

    res_prod = res_post.get('product', {})
    new_prod_id = str(res_prod.get('id', ''))
    vars_list = res_prod.get('variants', [])
    new_var_id = str(vars_list[0].get('id', '')) if vars_list else ''

    _save_product_shopify_ids(db, sku, new_prod_id, new_var_id)
    return True, new_prod_id, new_var_id, None


def _save_product_shopify_ids(db, sku, prod_id, var_id):
    if not db or not sku:
        return
    try:
        cur = db.cursor()
        cur.execute(
            "UPDATE products SET shopify_product_id = %s, shopify_variant_id = %s, shopify_synced_at = NOW() WHERE sku = %s",
            [prod_id, var_id, sku]
        )
        if hasattr(db, 'commit'):
            db.commit()
    except Exception as e:
        logger.warning(f"Error guardando IDs Shopify para SKU {sku}: {e}")


def sync_catalog_to_shopify(db=None, limit=100):
    """
    Sincroniza el catálogo activo en Siyash con Shopify aplicando metacampos y EAN.
    """
    import time
    if not db:
        return 0, 0, ["Base de datos no disponible"]

    cur = db.cursor(dictionary=True)
    sql = """
        SELECT sku, ean, nombre, linea, genero, formato, aroma_family,
               precio_mayorista, precio_venta, stock, imagen, aromas,
               shopify_product_id, shopify_variant_id
        FROM products
        WHERE is_active = 1 AND stock > 0 AND precio_venta > 0
        ORDER BY (shopify_product_id IS NOT NULL) ASC, linea, nombre
    """
    if limit and int(limit) > 0:
        sql += f" LIMIT {int(limit)}"

    cur.execute(sql)
    products = cur.fetchall()

    success_count = 0
    error_count = 0
    errors = []

    for p in products:
        ok, prod_id, var_id, err = sync_product_to_shopify(p, db=db)
        if ok:
            success_count += 1
        else:
            error_count += 1
            errors.append(f"{p['sku']}: {err}")
        time.sleep(0.35)

    return success_count, error_count, errors


def deactivate_shopify_products(shopify_product_ids, db=None):
    """
    Cambia a estado 'draft' (borrador) en Shopify una lista de shopify_product_id.
    Se usa al desactivar productos de la tienda (por ejemplo, perfumes ausentes de una lista Excel).
    """
    import time

    unique_ids = []
    seen = set()
    for raw_id in (shopify_product_ids or []):
        pid = str(raw_id or '').strip()
        if pid and pid not in seen:
            seen.add(pid)
            unique_ids.append(pid)

    shop, token = get_shopify_credentials(db)
    if not token or not unique_ids:
        return {'ok': True, 'updated': 0, 'skipped': True}

    updated_count = 0
    error_count = 0
    total = len(unique_ids)

    for idx, prod_id in enumerate(unique_ids):
        try:
            pid_payload = int(prod_id) if str(prod_id).isdigit() else prod_id
            ok, status, _, err = _shopify_request(
                shop,
                token,
                'PUT',
                f'products/{prod_id}.json',
                {'product': {'id': pid_payload, 'status': 'draft'}},
                timeout=8,
            )
            if ok:
                updated_count += 1
            else:
                error_count += 1
                logger.warning(f"No se pudo pasar a draft producto Shopify {prod_id} (HTTP {status}): {err}")
        except Exception as e:
            error_count += 1
            logger.warning(f"Excepción pasando a draft producto Shopify {prod_id}: {e}")

        if idx + 1 < total:
            time.sleep(0.25)

    return {'ok': True, 'updated': updated_count, 'errors': error_count}


def sync_free_shipping_to_shopify(enable=True, discount_code='ENVIOGRATIS', db=None):
    """
    Sincroniza o actualiza el Envío Gratis en Shopify.
    Prioriza Descuento Automático combinable vía GraphQL (`discountAutomaticFreeShippingCreate`)
    para que NO ocupe ni bloquee los cupones de descuento creados en /admin/cupones.
    Si el token no tiene el permiso `write_discounts`, hace fallback a PriceRule REST.
    """
    shop, token = get_shopify_credentials(db)
    if not token:
        return False, "Shopify no está conectado o falta el token de acceso."

    auto_key = 'shopify_free_shipping_auto_id'
    rule_key = 'shopify_free_shipping_rule_id'
    existing_auto_id = None
    existing_rule_id = None

    if db:
        try:
            cur = db.cursor(dictionary=True)
            cur.execute("SELECT setting_key, setting_value FROM settings WHERE setting_key IN (%s, %s)", [auto_key, rule_key])
            for row in cur.fetchall():
                if row['setting_key'] == auto_key and row['setting_value']:
                    existing_auto_id = str(row['setting_value']).strip()
                elif row['setting_key'] == rule_key and row['setting_value']:
                    existing_rule_id = str(row['setting_value']).strip()
        except Exception:
            pass

    if not enable:
        if existing_auto_id:
            del_mutation = """
            mutation discountAutomaticDelete($id: ID!) {
              discountAutomaticDelete(id: $id) {
                deletedAutomaticDiscountId
                userErrors { field message }
              }
            }
            """
            _shopify_graphql(shop, token, del_mutation, {"id": existing_auto_id})
            if db:
                from .db import set_setting
                set_setting(db, auto_key, '')

        if existing_rule_id:
            delete_coupon_from_shopify(existing_rule_id, db=db)
            if db:
                from .db import set_setting
                set_setting(db, rule_key, '')
        return True, "Envío gratis desactivado en Shopify."

    # 1. Intentar Descuento Automático combinable vía GraphQL (no usa código ni bloquea cupones)
    if existing_auto_id:
        upd_mutation = """
        mutation discountAutomaticFreeShippingUpdate($id: ID!, $freeShippingAutomaticDiscount: DiscountAutomaticFreeShippingInput!) {
          discountAutomaticFreeShippingUpdate(id: $id, freeShippingAutomaticDiscount: $freeShippingAutomaticDiscount) {
            automaticDiscountNode { id }
            userErrors { field message }
          }
        }
        """
        upd_vars = {
            "id": existing_auto_id,
            "freeShippingAutomaticDiscount": {
                "title": "Envío Gratis Siyash",
                "startsAt": datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ'),
                "appliesOnOneTimePurchase": True,
                "destination": {"all": True},
                "combinesWith": {"orderDiscounts": True, "productDiscounts": True}
            }
        }
        ok_gql, _, res_gql, _ = _shopify_graphql(shop, token, upd_mutation, upd_vars)
        node_id = (res_gql.get('discountAutomaticFreeShippingUpdate') or {}).get('automaticDiscountNode', {})
        if ok_gql and node_id and node_id.get('id'):
            return True, "Envío Gratis Automático activo en Shopify (100% compatible y combinable con tus cupones)."
        existing_auto_id = None

    create_mutation = """
    mutation discountAutomaticFreeShippingCreate($freeShippingAutomaticDiscount: DiscountAutomaticFreeShippingInput!) {
      discountAutomaticFreeShippingCreate(freeShippingAutomaticDiscount: $freeShippingAutomaticDiscount) {
        automaticDiscountNode { id }
        userErrors { field message }
      }
    }
    """
    create_vars = {
        "freeShippingAutomaticDiscount": {
            "title": "Envío Gratis Siyash",
            "startsAt": datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ'),
            "appliesOnOneTimePurchase": True,
            "destination": {"all": True},
            "combinesWith": {"orderDiscounts": True, "productDiscounts": True}
        }
    }
    ok_gql, status_gql, res_gql, err_gql = _shopify_graphql(shop, token, create_mutation, create_vars)
    if ok_gql:
        payload_res = res_gql.get('discountAutomaticFreeShippingCreate') or {}
        user_errors = payload_res.get('userErrors') or []
        node = payload_res.get('automaticDiscountNode') or {}
        if node.get('id'):
            if db:
                from .db import set_setting
                set_setting(db, auto_key, node['id'])
                # Limpiar regla manual antigua si existía para no duplicar
                if existing_rule_id:
                    delete_coupon_from_shopify(existing_rule_id, db=db)
                    set_setting(db, rule_key, '')
            return True, "Envío Gratis Automático activado en Shopify (combinable con todos tus cupones)."
        if user_errors:
            logger.warning(f"Shopify GraphQL userErrors: {user_errors}")

    # 2. Fallback REST (si la App aún no fue reautorizada con el scope write_discounts)
    payload = {
        "price_rule": {
            "title": discount_code,
            "target_type": "shipping_line",
            "target_selection": "all",
            "allocation_method": "across",
            "value_type": "percentage",
            "value": "-100.0",
            "customer_selection": "all",
            "starts_at": datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ')
        }
    }

    rule_id = existing_rule_id
    if rule_id:
        ok_put, status, res_put, err_put = _shopify_request(
            shop, token, 'PUT', f'price_rules/{rule_id}.json', payload
        )
        if not ok_put and status == 404:
            rule_id = None
        elif not ok_put:
            return False, f"Error actualizando regla en Shopify: {err_put}"

    if not rule_id:
        ok_post, status, res_post, err_post = _shopify_request(
            shop, token, 'POST', 'price_rules.json', payload
        )
        if not ok_post:
            return False, f"Error creando regla de envío gratis en Shopify: {err_post}"
        rule_id = str(res_post.get('price_rule', {}).get('id', ''))
        if rule_id and db:
            from .db import set_setting
            set_setting(db, rule_key, rule_id)

    if rule_id:
        code_payload = {"discount_code": {"code": discount_code}}
        _shopify_request(shop, token, 'POST', f'price_rules/{rule_id}/discount_codes.json', code_payload)

    return True, f"Regla de Envío Gratis ({discount_code}) activada por REST. Nota: reautorizá la App Shopify en Inventario para activar el modo Automático combinable con cupones."


def sync_prices_to_shopify_variants(db=None, limit=200):
    """
    Sincroniza rápidamente los precios de venta actualizados (con margen + costo de envío)
    a las variantes de Shopify vinculadas.
    """
    import time
    shop, token = get_shopify_credentials(db)
    if not token or not db:
        return 0, 0, "Shopify no conectado o sin base de datos"

    cur = db.cursor(dictionary=True)
    try:
        cur.execute('''
            SELECT sku, precio_venta, shopify_variant_id 
            FROM products 
            WHERE shopify_variant_id IS NOT NULL
              AND shopify_variant_id != ''
              AND is_active = 1 
              AND stock > 0 
              AND precio_venta > 0
            LIMIT %s
        ''', [limit])
        rows = cur.fetchall()
    finally:
        cur.close()

    updated = 0
    errors = 0
    for r in rows:
        try:
            var_id = int(str(r['shopify_variant_id']).strip())
        except (ValueError, TypeError):
            errors += 1
            continue
        price = str(r['precio_venta'])
        payload = {
            "variant": {
                "id": var_id,
                "price": price
            }
        }
        ok, status, _, err = _shopify_request(shop, token, 'PUT', f'variants/{var_id}.json', payload, timeout=5)
        if ok:
            updated += 1
        else:
            errors += 1
        time.sleep(0.15)

    return updated, errors, None


def _parse_shopify_datetime(raw_dt):
    """Convierte un timestamp ISO-8601 de Shopify a formato MySQL UTC (YYYY-MM-DD HH:MM:SS)."""
    if not raw_dt:
        return None
    try:
        dt = datetime.fromisoformat(str(raw_dt).replace('Z', '+00:00'))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt.strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        return None


def _strip_html_tags(text):
    """Elimina etiquetas HTML, decodifica entidades y colapsa espacios en texto plano seguro."""
    if text is None:
        return ''
    cleaned = re.sub(r'<[^>]+>', ' ', str(text))
    cleaned = html.unescape(cleaned)
    return re.sub(r'\s+', ' ', cleaned).strip()


def _format_gateway_name(raw_gateway):
    """Formatea nombres de pasarela snake_case (ej. mercado_pago -> Mercado Pago) preservando nombres legibles."""
    g = str(raw_gateway or '').strip()
    if not g:
        return None
    if '_' in g and g == g.lower():
        return g.replace('_', ' ').title()
    return g


def _compute_refund_telemetry(payload, transactions=None, financial_status_override=None):
    """
    Calcula (refund_status, refund_amount) combinando payload['refunds'] y las transacciones de Shopify,
    evitando doble conteo por ID de transacción.
    """
    payload = payload if isinstance(payload, dict) else {}
    shopify_financial_status = str(
        financial_status_override
        if financial_status_override is not None
        else (payload.get('financial_status') or 'paid')
    ).strip().lower()

    seen_txn_ids = set()
    has_pending = False
    has_failed = False
    success_sum = 0.0

    def _inspect_refund_txn(t):
        nonlocal has_pending, has_failed, success_sum
        if not isinstance(t, dict):
            return
        kind = str(t.get('kind') or '').strip().lower()
        if kind and kind != 'refund':
            return
        tid = str(t.get('id')).strip() if t.get('id') is not None else ''
        if tid:
            if tid in seen_txn_ids:
                return
            seen_txn_ids.add(tid)
        st = str(t.get('status') or '').strip().lower()
        if st == 'pending':
            has_pending = True
        elif st in ('failure', 'error'):
            has_failed = True
        elif st == 'success':
            try:
                amt = float(t.get('amount') or 0)
            except (ValueError, TypeError):
                amt = 0.0
            if amt > 0:
                success_sum += amt

    for t in (transactions or []):
        if isinstance(t, dict) and str(t.get('kind') or '').strip().lower() == 'refund':
            _inspect_refund_txn(t)

    for ref in (payload.get('refunds') or []):
        if not isinstance(ref, dict):
            continue
        ref_txns = ref.get('transactions') or []
        if ref_txns:
            for rt in ref_txns:
                _inspect_refund_txn(rt)
        else:
            rli_sum = 0.0
            for rli in (ref.get('refund_line_items') or []):
                if isinstance(rli, dict):
                    try:
                        rli_sum += float(rli.get('subtotal') or 0) + float(rli.get('total_tax') or 0)
                    except (ValueError, TypeError):
                        pass
            adj_sum = 0.0
            for adj in (ref.get('order_adjustments') or []):
                if isinstance(adj, dict):
                    try:
                        adj_sum += float(adj.get('amount') or 0)
                    except (ValueError, TypeError):
                        pass
            fallback_amt = rli_sum - adj_sum
            if fallback_amt > 0:
                success_sum += fallback_amt

    refund_amount = max(0, int(round(success_sum)))
    if has_pending:
        refund_status = 'pending'
    elif has_failed and shopify_financial_status != 'refunded':
        refund_status = 'failed'
    elif shopify_financial_status == 'refunded':
        refund_status = 'refunded'
    elif shopify_financial_status == 'partially_refunded' or refund_amount > 0:
        refund_status = 'partial'
    else:
        refund_status = 'none'

    return refund_status, refund_amount


def fetch_shopify_order_enrichment(shop, token, shopify_order_id):
    """
    Consulta transacciones, análisis de riesgo y eventos de un pedido en Shopify Admin REST API.
    Es best-effort: cada sub-consulta captura errores individualmente y nunca interrumpe la ingesta.
    """
    result = {
        'transactions': [],
        'payment_id': None,
        'gateway': None,
        'fraud_risk': None,
        'fraud_message': None,
        'events': [],
    }
    if not shop or not token or not shopify_order_id:
        return result

    shop_clean = str(shop).replace('https://', '').replace('http://', '').strip('/')
    oid_clean = str(shopify_order_id).strip()

    # 1. Transactions
    try:
        ok_t, _, body_t, _ = _shopify_request(
            shop_clean, token, 'GET', f'orders/{oid_clean}/transactions.json', timeout=10
        )
        if ok_t and isinstance(body_t, dict):
            cleaned_txns = []
            for t in (body_t.get('transactions') or []):
                if not isinstance(t, dict):
                    continue
                receipt = t.get('receipt') if isinstance(t.get('receipt'), dict) else {}
                t_payment_id = (
                    str(t.get('payment_id') or '').strip()
                    or str(receipt.get('payment_id') or '').strip()
                    or str(t.get('authorization') or '').strip()
                    or (str(t.get('id')).strip() if t.get('id') is not None else '')
                    or None
                )
                cleaned_txns.append({
                    'id': str(t.get('id')) if t.get('id') is not None else None,
                    'kind': str(t.get('kind') or '').strip().lower(),
                    'status': str(t.get('status') or '').strip().lower(),
                    'gateway': _format_gateway_name(t.get('gateway')),
                    'amount': str(t.get('amount') or '0'),
                    'currency': str(t.get('currency') or 'CLP').strip().upper(),
                    'payment_id': t_payment_id,
                    'authorization': str(t.get('authorization') or '').strip() or None,
                    'message': _strip_html_tags(t.get('message')) or None,
                    'created_at': str(t.get('created_at') or '').strip() or None,
                })
            result['transactions'] = cleaned_txns

            primary_candidates = [t for t in cleaned_txns if t['kind'] in ('sale', 'capture')]
            primary_candidates.sort(key=lambda t: 0 if t['status'] == 'success' else 1)
            if not primary_candidates:
                primary_candidates = cleaned_txns

            for cand in primary_candidates:
                if not result['payment_id'] and cand.get('payment_id'):
                    result['payment_id'] = cand['payment_id']
                if not result['gateway'] and cand.get('gateway'):
                    result['gateway'] = cand['gateway']
                if result['payment_id'] and result['gateway']:
                    break
    except Exception as e:
        logger.warning(f"Error consultando transactions de orden Shopify {oid_clean}: {e}")

    # 2. Risks
    try:
        ok_r, _, body_r, _ = _shopify_request(
            shop_clean, token, 'GET', f'orders/{oid_clean}/risks.json', timeout=10
        )
        if ok_r and isinstance(body_r, dict):
            rec_map = {'cancel': 'high', 'investigate': 'medium', 'accept': 'low'}
            severity_rank = {'low': 1, 'medium': 2, 'high': 3}
            best_rank = 0
            for r in (body_r.get('risks') or []):
                if not isinstance(r, dict):
                    continue
                rec = str(r.get('recommendation') or '').strip().lower()
                mapped = rec_map.get(rec)
                if not mapped:
                    continue
                rank = severity_rank[mapped]
                msg = _strip_html_tags(r.get('message'))[:255] or None
                if rank > best_rank:
                    best_rank = rank
                    result['fraud_risk'] = mapped
                    result['fraud_message'] = msg
                elif rank == best_rank and not result['fraud_message'] and msg:
                    result['fraud_message'] = msg
    except Exception as e:
        logger.warning(f"Error consultando risks de orden Shopify {oid_clean}: {e}")

    # 3. Events timeline
    try:
        ok_e, _, body_e, _ = _shopify_request(
            shop_clean, token, 'GET', f'orders/{oid_clean}/events.json?limit=50', timeout=10
        )
        if ok_e and isinstance(body_e, dict):
            cleaned_events = []
            for ev in (body_e.get('events') or []):
                if not isinstance(ev, dict):
                    continue
                msg = _strip_html_tags(ev.get('message') or ev.get('description') or ev.get('body') or '')
                verb = str(ev.get('verb') or '').strip() or None
                if not msg and not verb:
                    continue
                cleaned_events.append({
                    'created_at': str(ev.get('created_at') or '').strip() or None,
                    'message': msg,
                    'verb': verb,
                    'author': _strip_html_tags(ev.get('author')) or None,
                })
            cleaned_events.sort(key=lambda ev: str(ev.get('created_at') or ''), reverse=True)
            result['events'] = cleaned_events
    except Exception as e:
        logger.warning(f"Error consultando events de orden Shopify {oid_clean}: {e}")

    return result


def enrich_local_shopify_order(order_id, shopify_order_id, payload=None, db=None, fetch_order=False):
    """
    Enriquece una orden Shopify ya guardada en local con transacciones, payment_id, pasarela,
    reembolsos, análisis de fraude y cronología de eventos. Seguro para ejecutar en hilos daemon.
    """
    if not order_id or not shopify_order_id:
        return {'ok': False, 'error': 'Faltan identificadores de orden'}

    owns_db = False
    if db is None:
        from .db import get_db
        db = get_db()
        owns_db = True

    try:
        shop, token = get_shopify_credentials(db)
        if not token:
            return {'ok': False, 'error': 'Sin token de acceso de Shopify'}

        cur = db.cursor(dictionary=True)
        enrichment = fetch_shopify_order_enrichment(shop, token, shopify_order_id)

        order_payload = payload if isinstance(payload, dict) else None
        if fetch_order and order_payload is None:
            try:
                ok_o, _, body_o, _ = _shopify_request(
                    shop, token, 'GET', f'orders/{str(shopify_order_id).strip()}.json', timeout=10
                )
                if ok_o and isinstance(body_o, dict) and isinstance(body_o.get('order'), dict):
                    order_payload = body_o['order']
            except Exception as e:
                logger.warning(f"Error consultando orden completa Shopify {shopify_order_id}: {e}")

        if order_payload is not None:
            ingest_shopify_order(cur, order_payload, send_email=False, enrichment=enrichment)
            if hasattr(db, 'commit'):
                db.commit()
            return {'ok': True, 'enrichment': enrichment}

        cur.execute(
            "SELECT shopify_financial_status, payment_gateway FROM orders WHERE id = %s LIMIT 1",
            [order_id]
        )
        row = cur.fetchone() or {}
        existing_fin = str(row.get('shopify_financial_status') or 'paid').strip().lower()

        txns = enrichment.get('transactions') or []
        events = enrichment.get('events') or []
        refund_status, refund_amount = _compute_refund_telemetry(
            {'financial_status': existing_fin},
            transactions=txns,
            financial_status_override=existing_fin,
        )
        refund_status_param = refund_status if (refund_status != 'none' or txns) else None

        payment_id = (str(enrichment.get('payment_id') or '').strip()[:128]) or None
        gateway = (str(enrichment.get('gateway') or '').strip()[:120]) or None
        fraud_risk = (str(enrichment.get('fraud_risk') or '').strip().lower()[:20]) or None
        fraud_message = (str(enrichment.get('fraud_message') or '').strip()[:255]) or None
        txns_json = json.dumps(txns, ensure_ascii=False) if txns else None
        events_json = json.dumps(events, ensure_ascii=False) if events else None

        cur.execute(
            """UPDATE orders
               SET shopify_payment_id = COALESCE(%s, shopify_payment_id),
                   payment_gateway = CASE
                       WHEN %s IS NOT NULL AND %s != '' AND (payment_gateway IS NULL OR payment_gateway = '' OR payment_gateway = 'Shopify Online') THEN %s
                       ELSE COALESCE(NULLIF(payment_gateway, ''), %s)
                   END,
                   refund_status = COALESCE(%s, refund_status, 'none'),
                   refund_amount = GREATEST(COALESCE(refund_amount, 0), %s),
                   fraud_risk = COALESCE(%s, fraud_risk),
                   fraud_message = COALESCE(%s, fraud_message),
                   shopify_transactions_json = COALESCE(%s, shopify_transactions_json),
                   shopify_events_json = COALESCE(%s, shopify_events_json)
               WHERE id = %s""",
            [
                payment_id,
                gateway, gateway, gateway, gateway,
                refund_status_param,
                refund_amount,
                fraud_risk,
                fraud_message,
                txns_json,
                events_json,
                order_id,
            ]
        )
        if hasattr(db, 'commit'):
            db.commit()
        return {'ok': True, 'enrichment': enrichment}
    except Exception as e:
        logger.warning(f"Error enriqueciendo orden local #{order_id} (Shopify {shopify_order_id}): {e}")
        return {'ok': False, 'error': str(e)}
    finally:
        if owns_db:
            try:
                db.close()
            except Exception:
                pass


def ingest_shopify_order(cur, payload, send_email=False, decrement_stock=None, enrichment=None):
    """
    Ingesta una orden de Shopify de forma idempotente (tanto desde webhook como desde sync pull),
    mapeando confirmación, pago, pasarela, reembolsos, riesgo de fraude y cronología.
    Retorna: (order_id, created_bool, email_context_or_None).
    """
    if not isinstance(payload, dict):
        return None, False, None

    shopify_order_id = str(payload.get('id') or '').strip()
    if not shopify_order_id:
        return None, False, None

    financial_status = str(payload.get('financial_status') or 'paid').strip().lower()
    if financial_status not in ('paid', 'partially_paid', 'partially_refunded', 'refunded', 'voided', ''):
        return None, False, None

    enrichment = enrichment if isinstance(enrichment, dict) else {}

    raw_name = str(payload.get('name') or '').strip()
    order_number = payload.get('order_number')
    shopify_order_number = raw_name or (f"#{order_number}" if order_number else f"#{shopify_order_id}")

    shopify_confirmation_number = (str(payload.get('confirmation_number') or '').strip()[:64]) or None
    gateway_names = [str(g).strip() for g in (payload.get('payment_gateway_names') or []) if str(g).strip()]
    payment_gateway = (', '.join(gateway_names) or enrichment.get('gateway') or 'Shopify Online')[:120]
    shopify_payment_id = (
        str(enrichment.get('payment_id') or '').strip()
        or str(payload.get('checkout_id') or '').strip()
        or str(payload.get('checkout_token') or '').strip()
        or None
    )
    if shopify_payment_id:
        shopify_payment_id = shopify_payment_id[:128]

    shopify_financial_status = financial_status or 'paid'
    refund_status, refund_amount = _compute_refund_telemetry(
        payload,
        transactions=enrichment.get('transactions'),
        financial_status_override=shopify_financial_status,
    )
    fraud_risk = (str(enrichment.get('fraud_risk') or '').strip().lower()[:20]) or None
    fraud_message = (str(enrichment.get('fraud_message') or '').strip()[:255]) or None

    txns_list = enrichment.get('transactions') or []
    events_list = enrichment.get('events') or []
    shopify_transactions_json = json.dumps(txns_list, ensure_ascii=False) if txns_list else None
    shopify_events_json = json.dumps(events_list, ensure_ascii=False) if events_list else None

    customer = payload.get('customer') or {}
    shipping = payload.get('shipping_address') or {}
    billing = payload.get('billing_address') or {}

    email = (
        payload.get('email')
        or customer.get('email')
        or payload.get('contact_email')
        or ''
    ).strip().lower() or None

    first_name = (
        shipping.get('first_name')
        or customer.get('first_name')
        or billing.get('first_name')
        or ''
    ).strip()
    last_name = (
        shipping.get('last_name')
        or customer.get('last_name')
        or billing.get('last_name')
        or ''
    ).strip()
    nombre = (
        shipping.get('name')
        or f"{first_name} {last_name}".strip()
        or billing.get('name')
        or 'Cliente Shopify'
    ).strip()

    telefono = (
        shipping.get('phone')
        or customer.get('phone')
        or payload.get('phone')
        or billing.get('phone')
        or ''
    ).strip()

    addr_parts = [
        str(p).strip()
        for p in (shipping.get('address1'), shipping.get('address2'))
        if p and str(p).strip()
    ]
    shipping_address = ', '.join(addr_parts) or None

    commune_parts = [
        str(p).strip()
        for p in (shipping.get('city'), shipping.get('province'))
        if p and str(p).strip()
    ]
    if len(commune_parts) == 2 and commune_parts[0].lower() == commune_parts[1].lower():
        commune_parts = [commune_parts[0]]
    shipping_commune = ', '.join(commune_parts) or None

    fulfillment_status = str(payload.get('fulfillment_status') or '').strip().lower()
    if payload.get('cancelled_at') or shopify_financial_status == 'voided':
        target_status = 'cancelado'
        target_payment_status = 'cancelado'
        target_stage = 'cancelado'
    elif shopify_financial_status == 'refunded':
        target_status = 'cancelado'
        target_payment_status = 'reembolsado'
        target_stage = 'cancelado'
    else:
        target_status = 'pagado'
        target_payment_status = 'pagado'
        target_stage = 'despachado' if fulfillment_status == 'fulfilled' else 'recibido'

    link_token = f"SHOPIFY-{shopify_order_id}"
    gateway_preferred = payment_gateway if payment_gateway != 'Shopify Online' else None
    refund_status_update = (
        refund_status
        if (refund_status != 'none' or bool(txns_list) or bool(payload.get('refunds')))
        else None
    )

    # Deduplicación estricta por shopify_order_id o link_token
    cur.execute(
        """SELECT id, status, shopify_order_id, shopify_order_number, shipping_address,
                  shipping_commune, email, payment_status, payment_method, dispatch_stage
           FROM orders
           WHERE shopify_order_id = %s OR link_token = %s
           LIMIT 1""",
        [shopify_order_id, link_token]
    )
    existing = cur.fetchone()
    if existing:
        existing_id = existing['id']
        existing_cancelled = str(existing.get('status') or '').strip().lower() == 'cancelado'
        if existing_cancelled:
            # No sobrescribir un pedido cancelado localmente de vuelta a pagado; sí permitir marcar reembolsado
            if target_payment_status == 'reembolsado':
                cur.execute(
                    """UPDATE orders
                       SET shopify_order_id = COALESCE(NULLIF(shopify_order_id, ''), %s),
                           shopify_order_number = COALESCE(NULLIF(shopify_order_number, ''), %s),
                           shipping_address = COALESCE(NULLIF(shipping_address, ''), %s),
                           shipping_commune = COALESCE(NULLIF(shipping_commune, ''), %s),
                           email = COALESCE(NULLIF(email, ''), %s),
                           payment_method = 'shopify',
                           payment_status = 'reembolsado',
                           shopify_confirmation_number = COALESCE(%s, shopify_confirmation_number),
                           shopify_payment_id = COALESCE(%s, shopify_payment_id),
                           payment_gateway = COALESCE(%s, NULLIF(payment_gateway, ''), %s),
                           shopify_financial_status = COALESCE(%s, shopify_financial_status),
                           refund_status = COALESCE(%s, refund_status, 'none'),
                           refund_amount = GREATEST(COALESCE(refund_amount, 0), %s),
                           fraud_risk = COALESCE(%s, fraud_risk),
                           fraud_message = COALESCE(%s, fraud_message),
                           shopify_transactions_json = COALESCE(%s, shopify_transactions_json),
                           shopify_events_json = COALESCE(%s, shopify_events_json)
                       WHERE id = %s""",
                    [
                        shopify_order_id,
                        shopify_order_number,
                        shipping_address,
                        shipping_commune,
                        email,
                        shopify_confirmation_number,
                        shopify_payment_id,
                        gateway_preferred,
                        payment_gateway,
                        shopify_financial_status,
                        refund_status_update,
                        refund_amount,
                        fraud_risk,
                        fraud_message,
                        shopify_transactions_json,
                        shopify_events_json,
                        existing_id,
                    ]
                )
            else:
                cur.execute(
                    """UPDATE orders
                       SET shopify_order_id = COALESCE(NULLIF(shopify_order_id, ''), %s),
                           shopify_order_number = COALESCE(NULLIF(shopify_order_number, ''), %s),
                           shipping_address = COALESCE(NULLIF(shipping_address, ''), %s),
                           shipping_commune = COALESCE(NULLIF(shipping_commune, ''), %s),
                           email = COALESCE(NULLIF(email, ''), %s),
                           payment_method = 'shopify',
                           shopify_confirmation_number = COALESCE(%s, shopify_confirmation_number),
                           shopify_payment_id = COALESCE(%s, shopify_payment_id),
                           payment_gateway = COALESCE(%s, NULLIF(payment_gateway, ''), %s),
                           shopify_financial_status = COALESCE(%s, shopify_financial_status),
                           refund_status = COALESCE(%s, refund_status, 'none'),
                           refund_amount = GREATEST(COALESCE(refund_amount, 0), %s),
                           fraud_risk = COALESCE(%s, fraud_risk),
                           fraud_message = COALESCE(%s, fraud_message),
                           shopify_transactions_json = COALESCE(%s, shopify_transactions_json),
                           shopify_events_json = COALESCE(%s, shopify_events_json)
                       WHERE id = %s""",
                    [
                        shopify_order_id,
                        shopify_order_number,
                        shipping_address,
                        shipping_commune,
                        email,
                        shopify_confirmation_number,
                        shopify_payment_id,
                        gateway_preferred,
                        payment_gateway,
                        shopify_financial_status,
                        refund_status_update,
                        refund_amount,
                        fraud_risk,
                        fraud_message,
                        shopify_transactions_json,
                        shopify_events_json,
                        existing_id,
                    ]
                )
        elif target_status == 'cancelado':
            cur.execute(
                """UPDATE orders
                   SET shopify_order_id = COALESCE(NULLIF(shopify_order_id, ''), %s),
                       shopify_order_number = COALESCE(NULLIF(shopify_order_number, ''), %s),
                       shipping_address = COALESCE(NULLIF(shipping_address, ''), %s),
                       shipping_commune = COALESCE(NULLIF(shipping_commune, ''), %s),
                       email = COALESCE(NULLIF(email, ''), %s),
                       status = 'cancelado',
                       payment_status = %s,
                       payment_method = 'shopify',
                       dispatch_stage = 'cancelado',
                       shopify_confirmation_number = COALESCE(%s, shopify_confirmation_number),
                       shopify_payment_id = COALESCE(%s, shopify_payment_id),
                       payment_gateway = COALESCE(%s, NULLIF(payment_gateway, ''), %s),
                       shopify_financial_status = COALESCE(%s, shopify_financial_status),
                       refund_status = COALESCE(%s, refund_status, 'none'),
                       refund_amount = GREATEST(COALESCE(refund_amount, 0), %s),
                       fraud_risk = COALESCE(%s, fraud_risk),
                       fraud_message = COALESCE(%s, fraud_message),
                       shopify_transactions_json = COALESCE(%s, shopify_transactions_json),
                       shopify_events_json = COALESCE(%s, shopify_events_json)
                   WHERE id = %s""",
                [
                    shopify_order_id,
                    shopify_order_number,
                    shipping_address,
                    shipping_commune,
                    email,
                    target_payment_status,
                    shopify_confirmation_number,
                    shopify_payment_id,
                    gateway_preferred,
                    payment_gateway,
                    shopify_financial_status,
                    refund_status_update,
                    refund_amount,
                    fraud_risk,
                    fraud_message,
                    shopify_transactions_json,
                    shopify_events_json,
                    existing_id,
                ]
            )
        else:
            cur.execute(
                """UPDATE orders
                   SET shopify_order_id = COALESCE(NULLIF(shopify_order_id, ''), %s),
                       shopify_order_number = COALESCE(NULLIF(shopify_order_number, ''), %s),
                       shipping_address = COALESCE(NULLIF(shipping_address, ''), %s),
                       shipping_commune = COALESCE(NULLIF(shipping_commune, ''), %s),
                       email = COALESCE(NULLIF(email, ''), %s),
                       payment_status = 'pagado',
                       payment_method = 'shopify',
                       dispatch_stage = CASE
                           WHEN dispatch_stage IS NULL OR dispatch_stage = '' OR dispatch_stage = 'pendiente_pago' THEN %s
                           ELSE dispatch_stage
                       END,
                       shopify_confirmation_number = COALESCE(%s, shopify_confirmation_number),
                       shopify_payment_id = COALESCE(%s, shopify_payment_id),
                       payment_gateway = COALESCE(%s, NULLIF(payment_gateway, ''), %s),
                       shopify_financial_status = COALESCE(%s, shopify_financial_status),
                       refund_status = COALESCE(%s, refund_status, 'none'),
                       refund_amount = GREATEST(COALESCE(refund_amount, 0), %s),
                       fraud_risk = COALESCE(%s, fraud_risk),
                       fraud_message = COALESCE(%s, fraud_message),
                       shopify_transactions_json = COALESCE(%s, shopify_transactions_json),
                       shopify_events_json = COALESCE(%s, shopify_events_json)
                   WHERE id = %s""",
                [
                    shopify_order_id,
                    shopify_order_number,
                    shipping_address,
                    shipping_commune,
                    email,
                    target_stage,
                    shopify_confirmation_number,
                    shopify_payment_id,
                    gateway_preferred,
                    payment_gateway,
                    shopify_financial_status,
                    refund_status_update,
                    refund_amount,
                    fraud_risk,
                    fraud_message,
                    shopify_transactions_json,
                    shopify_events_json,
                    existing_id,
                ]
            )
        return existing_id, False, None

    try:
        total_price = int(round(float(payload.get('total_price') or 0)))
    except (ValueError, TypeError):
        total_price = 0

    try:
        descuento = int(round(float(payload.get('total_discounts') or 0)))
    except (ValueError, TypeError):
        descuento = 0

    cupon_codigo = None
    discount_codes = payload.get('discount_codes') or []
    if isinstance(discount_codes, list) and discount_codes:
        first_dc = discount_codes[0]
        if isinstance(first_dc, dict):
            cupon_codigo = str(first_dc.get('code') or '').strip().upper() or None
        elif isinstance(first_dc, str):
            cupon_codigo = first_dc.strip().upper() or None

    line_items = payload.get('line_items') or []
    items = []
    for it in line_items:
        raw_sku = str(it.get('sku') or '').strip()
        variant_id = it.get('variant_id')
        resolved_sku = raw_sku
        resolved_linea = str(it.get('vendor') or '').strip()

        if not resolved_sku and variant_id:
            try:
                cur.execute(
                    "SELECT sku, linea FROM products WHERE shopify_variant_id = %s LIMIT 1",
                    [str(variant_id)]
                )
                p_row = cur.fetchone()
                if p_row and p_row.get('sku'):
                    resolved_sku = p_row['sku']
                    if not resolved_linea:
                        resolved_linea = p_row.get('linea') or ''
            except Exception:
                pass

        if not resolved_sku:
            resolved_sku = f"SHPF-{variant_id or it.get('product_id') or '0'}"

        try:
            qty = max(1, int(it.get('quantity') or 1))
        except (ValueError, TypeError):
            qty = 1

        try:
            unit_price = int(round(float(it.get('price') or 0)))
        except (ValueError, TypeError):
            unit_price = 0

        item_title = str(it.get('name') or it.get('title') or resolved_sku).strip()
        items.append({
            'sku': resolved_sku,
            'nombre': item_title,
            'linea': resolved_linea,
            'qty': qty,
            'precio': unit_price
        })

    customer_id = None
    if email:
        cur.execute("SELECT id, puntos FROM customers WHERE LOWER(email) = LOWER(%s) LIMIT 1", [email])
        c_row = cur.fetchone()
        if c_row:
            customer_id = c_row['id']
        else:
            shopify_cid = str(customer.get('id') or '').strip() or None
            cust_nombre = (nombre or email.split('@')[0] or 'Cliente Shopify')[:120]
            cust_telefono = (telefono or '')[:50] or None
            pw_hash = generate_password_hash(secrets.token_urlsafe(24))
            try:
                cur.execute(
                    """INSERT INTO customers (nombre, email, telefono, password_hash, puntos, is_active, shopify_customer_id)
                       VALUES (%s, %s, %s, %s, 0, 1, %s)""",
                    [cust_nombre, email, cust_telefono, pw_hash, shopify_cid]
                )
                customer_id = cur.lastrowid
            except Exception as exc:
                if getattr(exc, 'errno', None) == 1062:
                    cur.execute("SELECT id FROM customers WHERE LOWER(email) = LOWER(%s) LIMIT 1", [email])
                    race_cust = cur.fetchone()
                    if race_cust:
                        customer_id = race_cust['id']
                else:
                    logger.warning(f"Error auto-creando cliente {email} en ingest_shopify_order: {exc}")

    puntos_ganados = int(total_price // 100) if (customer_id and total_price > 0 and target_status != 'cancelado') else 0
    items_json = json.dumps(items, ensure_ascii=False)

    created_at_mysql = _parse_shopify_datetime(payload.get('created_at'))

    try:
        if created_at_mysql:
            cur.execute(
                """INSERT INTO orders (
                       link_token, customer_id, nombre, telefono, email,
                       items_json, total, puntos_ganados, cupon_codigo, descuento,
                       status, payment_status, payment_method,
                       shopify_order_id, shopify_order_number,
                       shipping_address, shipping_commune, dispatch_stage,
                       shopify_confirmation_number, shopify_payment_id, payment_gateway,
                       shopify_financial_status, refund_status, refund_amount,
                       fraud_risk, fraud_message, shopify_transactions_json, shopify_events_json,
                       created_at
                   )
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'shopify', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [
                    link_token,
                    customer_id,
                    nombre,
                    telefono,
                    email,
                    items_json,
                    total_price,
                    puntos_ganados,
                    cupon_codigo,
                    descuento,
                    target_status,
                    target_payment_status,
                    shopify_order_id,
                    shopify_order_number,
                    shipping_address,
                    shipping_commune,
                    target_stage,
                    shopify_confirmation_number,
                    shopify_payment_id,
                    payment_gateway,
                    shopify_financial_status,
                    refund_status,
                    refund_amount,
                    fraud_risk,
                    fraud_message,
                    shopify_transactions_json,
                    shopify_events_json,
                    created_at_mysql,
                ]
            )
        else:
            cur.execute(
                """INSERT INTO orders (
                       link_token, customer_id, nombre, telefono, email,
                       items_json, total, puntos_ganados, cupon_codigo, descuento,
                       status, payment_status, payment_method,
                       shopify_order_id, shopify_order_number,
                       shipping_address, shipping_commune, dispatch_stage,
                       shopify_confirmation_number, shopify_payment_id, payment_gateway,
                       shopify_financial_status, refund_status, refund_amount,
                       fraud_risk, fraud_message, shopify_transactions_json, shopify_events_json
                   )
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'shopify', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [
                    link_token,
                    customer_id,
                    nombre,
                    telefono,
                    email,
                    items_json,
                    total_price,
                    puntos_ganados,
                    cupon_codigo,
                    descuento,
                    target_status,
                    target_payment_status,
                    shopify_order_id,
                    shopify_order_number,
                    shipping_address,
                    shipping_commune,
                    target_stage,
                    shopify_confirmation_number,
                    shopify_payment_id,
                    payment_gateway,
                    shopify_financial_status,
                    refund_status,
                    refund_amount,
                    fraud_risk,
                    fraud_message,
                    shopify_transactions_json,
                    shopify_events_json,
                ]
            )
    except Exception as exc:
        if getattr(exc, 'errno', None) == 1062:
            cur.execute(
                "SELECT id FROM orders WHERE shopify_order_id = %s OR link_token = %s LIMIT 1",
                [shopify_order_id, link_token]
            )
            race_row = cur.fetchone()
            return (race_row['id'] if race_row else None), False, None
        raise

    order_id = cur.lastrowid

    barcode_val = f"SIY-ORD-{int(order_id):06d}"
    cur.execute("UPDATE orders SET barcode_val = %s WHERE id = %s", [barcode_val, order_id])

    if customer_id and puntos_ganados > 0:
        cur.execute("UPDATE customers SET puntos = puntos + %s WHERE id = %s", [puntos_ganados, customer_id])
        cur.execute(
            """INSERT INTO customer_points_history (customer_id, puntos, motivo, order_id)
               VALUES (%s, %s, %s, %s)""",
            [customer_id, puntos_ganados, f'Compra Shopify {shopify_order_number} confirmada', order_id]
        )

    should_decrement_stock = (
        False
        if target_status == 'cancelado'
        else (
            bool(decrement_stock)
            if decrement_stock is not None
            else not (not send_email and fulfillment_status == 'fulfilled')
        )
    )
    if target_status != 'cancelado':
        for it in items:
            it_sku = it.get('sku')
            it_qty = int(it.get('qty') or 1)
            if it_sku and not str(it_sku).startswith('REW-'):
                try:
                    if should_decrement_stock:
                        cur.execute(
                            """UPDATE products
                               SET stock = GREATEST(0, COALESCE(stock, 0) - %s),
                                   sales_count = COALESCE(sales_count, 0) + %s,
                                   popularity_score = COALESCE(popularity_score, 0) + (%s * 20)
                               WHERE sku = %s""",
                            [it_qty, it_qty, it_qty, it_sku]
                        )
                    else:
                        cur.execute(
                            """UPDATE products
                               SET sales_count = COALESCE(sales_count, 0) + %s,
                                   popularity_score = COALESCE(popularity_score, 0) + (%s * 20)
                               WHERE sku = %s""",
                            [it_qty, it_qty, it_sku]
                        )
                except Exception as e:
                    logger.warning(f"Error actualizando stock/ventas para SKU {it_sku}: {e}")

    email_context = None
    if email and target_status != 'cancelado':
        email_context = {
            'id': order_id,
            'nombre': nombre,
            'telefono': telefono,
            'email': email,
            'items': items,
            'subtotal': total_price + descuento,
            'descuento': descuento,
            'cupon_codigo': cupon_codigo or '',
            'total': total_price,
            'puntos_ganados': puntos_ganados,
            'payment_status': target_payment_status,
            'payment_method': 'shopify',
            'shopify_order_number': shopify_order_number,
            'shopify_confirmation_number': shopify_confirmation_number,
            'shopify_payment_id': shopify_payment_id,
            'payment_gateway': payment_gateway,
            'metodo_pago': payment_gateway,
        }

    return order_id, True, email_context


def get_shopify_granted_scopes(shop, token, timeout=8):
    """Consulta los scopes efectivamente otorgados al token actual en Shopify."""
    if not shop or not token:
        return []
    shop_clean = shop.replace('https://', '').replace('http://', '').strip('/')
    url = f"https://{shop_clean}/admin/oauth/access_scopes.json"
    headers = {
        "X-Shopify-Access-Token": token,
        "Accept": "application/json",
        "User-Agent": "Siyash-Perfumeria/1.0"
    }
    req = urllib.request.Request(url, headers=headers, method='GET')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            return [s.get('handle') for s in (data.get('access_scopes') or []) if s.get('handle')]
    except Exception as e:
        logger.warning(f"No se pudieron consultar access_scopes en Shopify: {e}")
        return []


def sync_shopify_paid_orders(db=None):
    """
    Consulta pedidos pagados en Shopify Admin API y los ingesta de forma idempotente en Siyash
    sin enviar correos masivos por pedidos históricos.
    """
    owns_db = False
    if db is None:
        from .db import get_db
        db = get_db()
        owns_db = True

    try:
        shop, token = get_shopify_credentials(db)
        if not token:
            return {
                'ok': False,
                'error': 'Shopify no está conectado o falta el token de acceso. Autoriza la App en /admin/inventario.',
                'needs_reauth': True
            }

        ok, status_code, body, err = _shopify_request(
            shop,
            token,
            'GET',
            'orders.json?status=any&limit=100',
            timeout=15
        )
        if not ok:
            if status_code in (401, 403):
                scopes = get_shopify_granted_scopes(shop, token)
                scopes_str = ', '.join(scopes) if scopes else 'no disponibles'
                err_text = str(err or '').strip()
                if 'read_orders' in scopes:
                    hint = (
                        "El token SÍ tiene 'read_orders', pero Shopify bloquea leer datos de pedidos "
                        "(habitualmente por aprobación de Protected Customer Data en el Dev Dashboard / Partners de Shopify)."
                    )
                else:
                    hint = (
                        "Falta el scope 'read_orders' en el token activo "
                        "(verifica que 'read_orders' esté habilitado en la configuración de la App en Shopify y vuelve a autorizar desde Inventario)."
                    )
                return {
                    'ok': False,
                    'error': (
                        f"Sin permiso para leer pedidos en Shopify (HTTP {status_code}). {hint} "
                        f"Detalle Shopify: {err_text or 'sin detalle'} | Scopes activos: [{scopes_str}]"
                    ),
                    'needs_reauth': True,
                    'status_code': status_code,
                    'granted_scopes': scopes,
                    'shopify_error': err_text
                }
            return {
                'ok': False,
                'error': f"Error consultando pedidos pagados en Shopify (HTTP {status_code}): {err}",
                'needs_reauth': False,
                'status_code': status_code
            }

        raw_orders = body.get('orders') or []
        orders = [
            o for o in raw_orders
            if isinstance(o, dict)
            and str(o.get('financial_status') or '').strip().lower() in ('paid', 'partially_refunded', 'refunded')
        ]
        cur = db.cursor(dictionary=True)
        count_new = 0
        count_existing = 0

        for order_payload in orders:
            sh_oid = str(order_payload.get('id') or '').strip()
            enrichment = fetch_shopify_order_enrichment(shop, token, sh_oid)
            oid, created, _ = ingest_shopify_order(cur, order_payload, send_email=False, enrichment=enrichment)
            if oid is not None:
                if created:
                    count_new += 1
                else:
                    count_existing += 1

        if hasattr(db, 'commit'):
            db.commit()

        return {
            'ok': True,
            'imported': count_new,
            'existing': count_existing,
            'total': len(orders)
        }
    finally:
        if owns_db:
            try:
                db.close()
            except Exception:
                pass


def sync_shopify_customers(db=None):
    """
    Sincroniza clientes desde Shopify Admin API (GET customers.json) hacia la tabla customers de Siyash.
    No sobrescribe contraseñas ni puntos de cuentas existentes y vincula pedidos previos por email.
    """
    owns_db = False
    if db is None:
        from .db import get_db
        db = get_db()
        owns_db = True

    try:
        shop, token = get_shopify_credentials(db)
        if not token:
            return {
                'ok': False,
                'error': 'Shopify no está conectado o falta el token de acceso. Autoriza la App en /admin/inventario.',
                'needs_reauth': True
            }

        ok, status_code, body, err = _shopify_request(
            shop,
            token,
            'GET',
            'customers.json?limit=250',
            timeout=15
        )
        if not ok:
            if status_code in (401, 403):
                scopes = get_shopify_granted_scopes(shop, token)
                scopes_str = ', '.join(scopes) if scopes else 'no disponibles'
                err_text = str(err or '').strip()
                if 'read_customers' in scopes or 'write_customers' in scopes:
                    hint = (
                        "El token SÍ tiene permiso de clientes, pero Shopify bloquea leer datos de clientes "
                        "(habitualmente por aprobación de Protected Customer Data en el Dev Dashboard / Partners de Shopify)."
                    )
                else:
                    hint = (
                        "Falta el scope 'read_customers' en el token activo "
                        "(verifica que 'read_customers' esté habilitado en la configuración de la App en Shopify y vuelve a autorizar desde Inventario)."
                    )
                return {
                    'ok': False,
                    'error': (
                        f"Sin permiso para leer clientes en Shopify (HTTP {status_code}). {hint} "
                        f"Detalle Shopify: {err_text or 'sin detalle'} | Scopes activos: [{scopes_str}]"
                    ),
                    'needs_reauth': True,
                    'status_code': status_code,
                    'granted_scopes': scopes,
                    'shopify_error': err_text
                }
            return {
                'ok': False,
                'error': f"Error consultando clientes en Shopify (HTTP {status_code}): {err}",
                'needs_reauth': False,
                'status_code': status_code
            }

        customers_list = body.get('customers') or []
        cur = db.cursor(dictionary=True)
        imported = 0
        updated = 0

        for c in customers_list:
            if not isinstance(c, dict):
                continue
            email = str(c.get('email') or '').strip().lower()
            if not email:
                continue

            shopify_cid = str(c.get('id') or '').strip() or None
            default_addr = c.get('default_address') or {}
            first_name = str(c.get('first_name') or '').strip()
            last_name = str(c.get('last_name') or '').strip()
            full_name = f"{first_name} {last_name}".strip()
            nombre = (
                full_name
                or str(default_addr.get('name') or '').strip()
                or email.split('@')[0]
                or 'Cliente Shopify'
            ).strip()[:120]
            telefono = (
                str(c.get('phone') or '').strip()
                or str(default_addr.get('phone') or '').strip()
            )[:50] or None
            created_at_mysql = _parse_shopify_datetime(c.get('created_at'))

            cur.execute(
                """SELECT id, nombre, telefono, shopify_customer_id
                   FROM customers
                   WHERE shopify_customer_id = %s OR LOWER(email) = %s
                   LIMIT 1""",
                [shopify_cid, email]
            )
            existing = cur.fetchone()

            customer_id = None
            if existing:
                customer_id = existing['id']
                cur.execute(
                    """UPDATE customers
                       SET shopify_customer_id = COALESCE(NULLIF(shopify_customer_id, ''), %s),
                           nombre = COALESCE(NULLIF(nombre, ''), %s),
                           telefono = COALESCE(NULLIF(telefono, ''), %s)
                       WHERE id = %s""",
                    [shopify_cid, nombre, telefono, customer_id]
                )
                updated += 1
            else:
                pw_hash = generate_password_hash(secrets.token_urlsafe(24))
                try:
                    if created_at_mysql:
                        cur.execute(
                            """INSERT INTO customers (nombre, email, telefono, password_hash, puntos, is_active, shopify_customer_id, created_at)
                               VALUES (%s, %s, %s, %s, 0, 1, %s, %s)""",
                            [nombre, email, telefono, pw_hash, shopify_cid, created_at_mysql]
                        )
                    else:
                        cur.execute(
                            """INSERT INTO customers (nombre, email, telefono, password_hash, puntos, is_active, shopify_customer_id)
                               VALUES (%s, %s, %s, %s, 0, 1, %s)""",
                            [nombre, email, telefono, pw_hash, shopify_cid]
                        )
                    customer_id = cur.lastrowid
                    imported += 1
                except Exception as exc:
                    if getattr(exc, 'errno', None) == 1062:
                        cur.execute("SELECT id FROM customers WHERE LOWER(email) = %s LIMIT 1", [email])
                        race_row = cur.fetchone()
                        if race_row:
                            customer_id = race_row['id']
                            cur.execute(
                                """UPDATE customers
                                   SET shopify_customer_id = COALESCE(NULLIF(shopify_customer_id, ''), %s),
                                       nombre = COALESCE(NULLIF(nombre, ''), %s),
                                       telefono = COALESCE(NULLIF(telefono, ''), %s)
                                   WHERE id = %s""",
                                [shopify_cid, nombre, telefono, customer_id]
                            )
                            updated += 1
                    else:
                        raise

            if customer_id:
                cur.execute(
                    "UPDATE orders SET customer_id = %s WHERE customer_id IS NULL AND LOWER(email) = %s",
                    [customer_id, email]
                )

        if hasattr(db, 'commit'):
            db.commit()

        return {
            'ok': True,
            'imported': imported,
            'updated': updated,
            'total': len(customers_list)
        }
    finally:
        if owns_db:
            try:
                db.close()
            except Exception:
                pass


def _register_single_webhook(shop, access_token, topic, callback_url):
    """Registra de forma idempotente un webhook específico en Shopify."""
    ok_list, _, body_list, err_list = _shopify_request(
        shop, access_token, 'GET', f'webhooks.json?topic={urllib.parse.quote(topic)}', timeout=10
    )
    if ok_list:
        for wh in (body_list.get('webhooks') or []):
            addr = str(wh.get('address') or '').strip().rstrip('/')
            if addr == callback_url.strip().rstrip('/'):
                return {
                    'ok': True,
                    'already_exists': True,
                    'webhook_id': wh.get('id'),
                    'topic': topic,
                    'address': callback_url,
                }

    payload = {
        "webhook": {
            "topic": topic,
            "address": callback_url,
            "format": "json"
        }
    }
    ok_create, status_create, body_create, err_create = _shopify_request(
        shop, access_token, 'POST', 'webhooks.json', payload, timeout=10
    )
    if ok_create:
        return {
            'ok': True,
            'created': True,
            'webhook_id': (body_create.get('webhook') or {}).get('id'),
            'topic': topic,
            'address': callback_url,
        }

    return {
        'ok': False,
        'status_code': status_create,
        'topic': topic,
        'address': callback_url,
        'error': str(err_create or err_list or f'No se pudo registrar webhook {topic}')
    }


def register_shopify_order_webhooks(
    shop=None,
    access_token=None,
    base_url='https://siyash.cl',
    db=None
):
    """
    Asegura de forma idempotente los webhooks de pedidos y reembolsos de Shopify:
    - orders/paid -> {base_url}/api/webhooks/shopify/order-paid
    - orders/updated -> {base_url}/api/webhooks/shopify/order-updated
    - refunds/create -> {base_url}/api/webhooks/shopify/refund-created
    """
    try:
        if not shop or not access_token:
            cred_shop, cred_token = get_shopify_credentials(db)
            shop = shop or cred_shop
            access_token = access_token or cred_token

        if not access_token:
            return {'ok': False, 'error': 'Sin token de acceso de Shopify.', 'webhooks': {}}

        shop = shop.replace('https://', '').replace('http://', '').strip('/')
        clean_base = str(base_url or 'https://siyash.cl').strip().rstrip('/')

        targets = [
            ('orders/paid', f'{clean_base}/api/webhooks/shopify/order-paid'),
            ('orders/updated', f'{clean_base}/api/webhooks/shopify/order-updated'),
            ('refunds/create', f'{clean_base}/api/webhooks/shopify/refund-created'),
        ]
        results = {}
        errors = []
        for topic, url in targets:
            r = _register_single_webhook(shop, access_token, topic, url)
            results[topic] = r
            if not r.get('ok'):
                errors.append(f"{topic}: {r.get('error')}")

        all_ok = all(r.get('ok') for r in results.values())
        any_ok = any(r.get('ok') for r in results.values())
        return {
            'ok': all_ok,
            'any_ok': any_ok,
            'webhooks': results,
            'error': '; '.join(errors) if errors else None,
        }
    except Exception as e:
        logger.warning(f"Error registrando webhooks de pedidos en Shopify: {e}")
        return {'ok': False, 'error': str(e), 'webhooks': {}}


def register_shopify_order_paid_webhook(
    shop=None,
    access_token=None,
    callback_url='https://siyash.cl/api/webhooks/shopify/order-paid',
    db=None
):
    """
    Asegura que exista el webhook 'orders/paid' apuntando a Siyash.
    Es best-effort: nunca lanza excepciones ni rompe el flujo OAuth.
    """
    try:
        if not shop or not access_token:
            cred_shop, cred_token = get_shopify_credentials(db)
            shop = shop or cred_shop
            access_token = access_token or cred_token

        if not access_token:
            return {'ok': False, 'error': 'Sin token de acceso de Shopify.'}

        shop = shop.replace('https://', '').replace('http://', '').strip('/')
        return _register_single_webhook(shop, access_token, 'orders/paid', callback_url)
    except Exception as e:
        logger.warning(f"Error registrando webhook orders/paid en Shopify: {e}")
        return {'ok': False, 'error': str(e)}
