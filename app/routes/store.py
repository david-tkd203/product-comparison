import json
import os
import threading
import time
from datetime import datetime
import urllib.parse
from flask import Blueprint, current_app, render_template, request, jsonify, session, flash, redirect, url_for
from .. import csrf, limiter

from ..db import get_db
from ..utils import _norm_genero, _genero_sql_conds, AROMA_FAMILIES, _classify_family
from ..audit import log_event

store_bp = Blueprint('store', __name__)

_NAV_CACHE = None
_NAV_CACHE_TIME = 0

def inject_nav_data():
    global _NAV_CACHE, _NAV_CACHE_TIME
    if request.path.startswith('/static/'):
        return {}
        
    now = time.time()
    if _NAV_CACHE is not None and (now - _NAV_CACHE_TIME) < 300:
        return dict(nav_marcas=_NAV_CACHE)
        
    try:
        db = get_db()
        marcas = db.cursor(dictionary=True)
        # Optimized: image is now in products.imagen
        marcas.execute('''
            SELECT linea, COUNT(*) AS n, MAX(imagen) AS imagen
            FROM products
            WHERE is_active = 1 AND stock > 0 AND linea IS NOT NULL AND linea != '' AND imagen IS NOT NULL
            GROUP BY linea
            ORDER BY n DESC LIMIT 6
        ''')
        marcas = marcas.fetchall()
        _NAV_CACHE = marcas
        _NAV_CACHE_TIME = now
        return dict(nav_marcas=marcas)
    except Exception:
        return dict(nav_marcas=[])


def _get_margen(db):
    from ..db import _get_margen as get_m
    return get_m(db)


def _tienda_sql():
    return '''SELECT p.sku, p.ean, p.nombre, p.linea, p.genero, p.formato, p.aroma_family, p.stock,
                     p.precio_mayorista, p.precio_venta, p.imagen, p.aromas,
                     p.en_cyber, p.descuento_cyber_pct,
                     p.en_navidad, p.descuento_navidad_pct,
                     COALESCE(p.views_count, 0) AS views_count,
                     COALESCE(p.sales_count, 0) AS sales_count,
                     COALESCE(p.popularity_score, 0) AS popularity_score
              FROM products p
              WHERE p.is_active = 1 AND p.stock > 0'''


def _apply_product_promo(p, prefer_navidad=False):
    cyber_pct = int(p.get('descuento_cyber_pct') or 0) if p.get('en_cyber') else 0
    navidad_pct = int(p.get('descuento_navidad_pct') or 0) if p.get('en_navidad') else 0
    cyber_pct = max(0, cyber_pct)
    navidad_pct = max(0, navidad_pct)

    winner = None
    pct = 0
    if cyber_pct > 0 and navidad_pct > 0:
        if navidad_pct > cyber_pct:
            winner, pct = 'navidad', navidad_pct
        elif cyber_pct > navidad_pct:
            winner, pct = 'cyber', cyber_pct
        else:
            winner = 'navidad' if prefer_navidad else 'cyber'
            pct = navidad_pct
    elif navidad_pct > 0:
        winner, pct = 'navidad', navidad_pct
    elif cyber_pct > 0:
        winner, pct = 'cyber', cyber_pct

    precio_orig = int(p.get('precio_venta') or 0)
    if winner and pct > 0 and precio_orig > 0:
        precio_promo = int(round((precio_orig * (100 - pct) / 100.0) / 1000) * 1000)
        p['precio_original'] = precio_orig
        p['precio_venta'] = precio_promo
        p['promo_type'] = winner
        p['promo_pct'] = pct
    else:
        p['promo_type'] = None
        p['promo_pct'] = 0
    return p


def _is_navidad_mode_active():
    try:
        settings_map = inject_settings_data().get('settings') or {}
        return str(settings_map.get('navidad_mode_active') or '0') == '1'
    except Exception:
        return False


def _enrich_products(products):
    prefer_navidad = _is_navidad_mode_active()
    for p in products:
        p['genero_norm'] = _norm_genero(p.get('genero'))
        p['notas'] = {}
        if p.get('aromas'):
            try:
                p['notas'] = json.loads(p['aromas'])
            except (json.JSONDecodeError, TypeError):
                p['notas'] = {}
        familias = _classify_family(p['notas']) if p['notas'] else []
        if not familias and p.get('aroma_family'):
            familias = [p['aroma_family']]
        p['familias'] = familias

        _apply_product_promo(p, prefer_navidad=prefer_navidad)
    return products


_HOME_CACHE = {'time': 0, 'html': None}
_CATALOGO_CACHE = {}
_SETTINGS_CACHE = None
_SETTINGS_CACHE_TIME = 0

def clear_store_cache():
    global _HOME_CACHE, _CATALOGO_CACHE
    _HOME_CACHE = {'time': 0, 'html': None}
    _CATALOGO_CACHE = {}

def clear_settings_cache():
    global _SETTINGS_CACHE, _SETTINGS_CACHE_TIME
    _SETTINGS_CACHE = None
    _SETTINGS_CACHE_TIME = 0

_SENSITIVE_SETTINGS_KEYS = {'smtp_password', 'shopify_access_token', 'shopify_client_secret', 'ig_access_token'}

def inject_settings_data():
    global _SETTINGS_CACHE, _SETTINGS_CACHE_TIME
    now = time.time()
    if _SETTINGS_CACHE is not None and (now - _SETTINGS_CACHE_TIME) < 15:
        return dict(settings=_SETTINGS_CACHE)
    try:
        db = get_db()
        cur = db.cursor(dictionary=True)
        cur.execute("SELECT setting_key, setting_value FROM settings")
        rows = cur.fetchall()
        _SETTINGS_CACHE = {
            r['setting_key']: r['setting_value']
            for r in rows
            if r.get('setting_key') not in _SENSITIVE_SETTINGS_KEYS
        }
        _SETTINGS_CACHE_TIME = now
        return dict(settings=_SETTINGS_CACHE)
    except Exception:
        return dict(settings=_SETTINGS_CACHE or {})

@store_bp.route('/media/ig-publish/<filename>')
def serve_ig_publish_image(filename):
    """Serve temporary 1080p JPEGs over public HTTPS so Meta's Instagram API can fetch them."""
    from flask import send_from_directory, abort
    from ..instagram_api import IG_PUBLISH_DIR, IG_FILENAME_RE
    if not IG_FILENAME_RE.match(filename or ''):
        abort(404)
    return send_from_directory(IG_PUBLISH_DIR, filename, mimetype='image/jpeg', max_age=300)


@store_bp.route('/')
def tienda_home():
    global _HOME_CACHE
    now = time.time()
    if _HOME_CACHE['html'] and (now - _HOME_CACHE['time']) < 60:
        return _HOME_CACHE['html']

    db = get_db()
    cur = db.cursor(dictionary=True)
    
    cur.execute(_tienda_sql() + '''
        ORDER BY (p.imagen IS NOT NULL AND p.imagen != '') DESC,
                 (p.popularity_score > 0) DESC,
                 p.popularity_score DESC,
                 p.views_count DESC,
                 (p.precio_venta BETWEEN 25000 AND 80000) DESC,
                 p.stock DESC,
                 p.precio_venta ASC
        LIMIT 24''')
    destacados = cur.fetchall()
    _enrich_products(destacados)

    cur.execute('SELECT COUNT(*) AS cnt FROM products WHERE is_active = 1 AND stock > 0')
    total = cur.fetchone()['cnt']

    def _count_genero(genero_norm):
        cur.execute('SELECT COUNT(*) AS cnt FROM products WHERE is_active = 1 AND stock > 0 AND genero = %s', [genero_norm])
        cnt = cur.fetchone()['cnt']
        if cnt > 0:
            return cnt
        conds, pats = _genero_sql_conds(genero_norm)
        if not conds: return 0
        sql = 'SELECT COUNT(*) AS cnt FROM products p WHERE is_active = 1 AND stock > 0 AND (' + ' OR '.join(conds) + ')'
        cur.execute(sql, pats)
        return cur.fetchone()['cnt']

    n_hombre = _count_genero('Hombre')
    n_mujer = _count_genero('Mujer')
    n_unisex = max(0, total - n_hombre - n_mujer)

    # Optimized brands query
    cur.execute('''
        SELECT linea, COUNT(*) AS n, MAX(imagen) AS imagen
        FROM products
        WHERE is_active = 1 AND stock > 0
        GROUP BY linea 
        ORDER BY n DESC LIMIT 16
    ''')
    marcas = cur.fetchall()

    cur.execute('''SELECT aroma_family AS fam, COUNT(*) AS n FROM products
                   WHERE is_active = 1 AND stock > 0 AND aroma_family IS NOT NULL
                   GROUP BY aroma_family ORDER BY n DESC''')
    familias = cur.fetchall()

    home_reviews = []
    reviews_total = 0
    reviews_avg = 0.0
    try:
        cur.execute('''
            SELECT id, product_sku, product_nombre, autor_nombre, autor_ciudad,
                   rating, titulo, comentario, is_verified, created_at
            FROM reviews
            WHERE is_visible = 1
            ORDER BY created_at DESC
            LIMIT 6
        ''')
        raw_reviews = cur.fetchall() or []
        home_reviews = [r for r in raw_reviews if isinstance(r, dict) and 'autor_nombre' in r and 'rating' in r]

        cur.execute('''
            SELECT COUNT(*) AS cnt, ROUND(AVG(rating), 1) AS avg_rating
            FROM reviews
            WHERE is_visible = 1
        ''')
        rev_stats = cur.fetchone() or {}
        if isinstance(rev_stats, dict) and 'avg_rating' in rev_stats:
            reviews_total = int(rev_stats.get('cnt') or 0)
            reviews_avg = float(rev_stats.get('avg_rating') or 0)
        elif home_reviews:
            reviews_total = len(home_reviews)
            reviews_avg = round(sum(int(r['rating']) for r in home_reviews) / len(home_reviews), 1)
    except Exception:
        home_reviews = []
        reviews_total = 0
        reviews_avg = 0.0
    
    html = render_template('tienda/home.html', destacados=destacados,
                           total=total, n_hombre=n_hombre, n_mujer=n_mujer,
                           n_unisex=n_unisex, marcas=marcas, familias=familias,
                           home_reviews=home_reviews, reviews_total=reviews_total,
                           reviews_avg=reviews_avg)
    _HOME_CACHE = {'time': now, 'html': html}
    return html


_CATALOGO_CACHE = {}

def _catalogo_response(preset_genero=None):
    global _CATALOGO_CACHE
    now = time.time()
    if len(_CATALOGO_CACHE) > 200:
        # Remove oldest 50 entries to avoid full cache miss spikes
        oldest = sorted(_CATALOGO_CACHE.keys(), key=lambda k: _CATALOGO_CACHE[k]['time'])[:50]
        for k in oldest:
            _CATALOGO_CACHE.pop(k, None)
        
    cache_key = request.full_path
    if preset_genero:
        cache_key = f"preset_{preset_genero}_{cache_key}"
        
    if cache_key in _CATALOGO_CACHE and (now - _CATALOGO_CACHE[cache_key]['time']) < 300:
        return _CATALOGO_CACHE[cache_key]['html']

    q = request.args.get('q', '').strip()
    genero_raw = preset_genero or (request.args.get('genero', '').strip() or None)
    genero = _norm_genero(genero_raw) if genero_raw else None
    linea = request.args.get('linea', '').strip()
    familia = request.args.get('familia', '').strip()
    sort = request.args.get('sort', 'destacados').strip()
    page = max(1, int(request.args.get('page', 1) or 1))
    per_page = 24

    def _int_arg(name):
        try:
            v = int(float(request.args.get(name, '') or 0))
            return v if v > 0 else None
        except ValueError:
            return None

    pmin = _int_arg('pmin')
    pmax = _int_arg('pmax')

    db = get_db()
    cur = db.cursor(dictionary=True)

    cur.execute('''SELECT DISTINCT linea FROM products
                   WHERE is_active = 1 AND stock > 0
                   ORDER BY linea''')
    lineas = [r['linea'] for r in cur.fetchall()]

    sql = _tienda_sql()
    params = []
    conditions = []
    if q:
        conditions.append('(p.nombre LIKE %s OR p.linea LIKE %s OR p.sku LIKE %s)')
        like = f'%{q}%'
        params.extend([like, like, like])
    if linea:
        conditions.append('p.linea = %s')
        params.append(linea)
    if genero:
        conds, pats = _genero_sql_conds(genero)
        if conds:
            conditions.append('(' + ' OR '.join(conds) + ')')
            params.extend(pats)
    if familia and familia in AROMA_FAMILIES:
        fam_conds = ['p.aroma_family = %s']
        params.append(familia)
        for kw in AROMA_FAMILIES[familia]:
            fam_conds.append('p.aromas LIKE %s')
            params.append(f'%{kw}%')
        conditions.append('(' + ' OR '.join(fam_conds) + ')')
    if pmin:
        conditions.append('p.precio_venta >= %s')
        params.append(pmin)
    if pmax:
        conditions.append('p.precio_venta <= %s')
        params.append(pmax)
    if conditions:
        sql += ' AND ' + ' AND '.join(conditions)

    sort_map = {
        'destacados': "(p.imagen IS NOT NULL AND p.imagen != '') DESC, (p.popularity_score > 0) DESC, p.popularity_score DESC, p.views_count DESC, (p.precio_venta BETWEEN 25000 AND 80000) DESC, p.stock DESC, p.precio_venta ASC",
        'precio_asc': 'p.precio_venta ASC',
        'precio_desc': 'p.precio_venta DESC',
        'nombre': 'p.nombre ASC',
        'marca': 'p.linea ASC, p.nombre ASC',
    }
    sql += f' ORDER BY {sort_map.get(sort, sort_map["destacados"])}'

    cur.execute(f'SELECT COUNT(*) AS cnt FROM ({sql}) AS t', params)
    total = cur.fetchone()['cnt']
    offset = (page - 1) * per_page
    
    cur.execute(f'{sql} LIMIT %s OFFSET %s', params + [per_page, offset])
    products = cur.fetchall()
    total_pages = (total + per_page - 1) // per_page if total else 1
    _enrich_products(products)

    cur.execute('''SELECT MIN(precio_venta) AS pmin, MAX(precio_venta) AS pmax
                   FROM products
                   WHERE is_active = 1 AND stock > 0''')
    bounds = cur.fetchone()

    html = render_template('tienda/catalogo.html', products=products, q=q,
                           genero=genero, linea=linea, familia=familia, sort=sort,
                           pmin=pmin, pmax=pmax,
                           bounds_min=int(bounds['pmin'] or 0) if bounds['pmin'] else 0,
                           bounds_max=int(bounds['pmax'] or 0) if bounds['pmax'] else 0,
                           lineas=lineas, familias=sorted(AROMA_FAMILIES.keys()),
                           total=total, page=page, per_page=per_page,
                           total_pages=total_pages, preset=preset_genero or '')
    _CATALOGO_CACHE[cache_key] = {'time': now, 'html': html}
    return html

@store_bp.route('/perfumes')
def tienda_catalogo():
    return _catalogo_response(None)

@store_bp.route('/hombre')
def tienda_hombre():
    return _catalogo_response('Hombre')

@store_bp.route('/mujer')
def tienda_mujer():
    return _catalogo_response('Mujer')

@store_bp.route('/nosotros')
def tienda_nosotros():
    return render_template('tienda/nosotros.html')

@store_bp.route('/terminos-servicio')
def tienda_terminos():
    return render_template('tienda/politicas.html', active_tab='terminos')

@store_bp.route('/politica-privacidad')
def tienda_privacidad():
    return render_template('tienda/politicas.html', active_tab='privacidad')

@store_bp.route('/politica-reembolso')
def tienda_reembolso():
    return render_template('tienda/politicas.html', active_tab='reembolso')

@store_bp.route('/politica-envio')
def tienda_envio():
    return render_template('tienda/politicas.html', active_tab='envio')

@store_bp.route('/contacto')
def tienda_contacto():
    return render_template('tienda/politicas.html', active_tab='contacto')

@store_bp.route('/catalogo')
def tienda_catalogo_alias():
    return _catalogo_response(None)

@store_bp.route('/unisex')
def tienda_unisex():
    return _catalogo_response('Unisex')

@store_bp.route('/c/<path:subpath>')
def legacy_catalog(subpath=None):
    return _catalogo_response(None)

@store_bp.route('/producto/<path:sku>')
def tienda_producto(sku):
    clean_sku = (sku or '').strip()
    db = get_db()
    cur = db.cursor(dictionary=True)
    # Search for product in catalog (case-insensitive)
    cur.execute('''SELECT p.sku, p.ean, p.nombre, p.linea, p.genero, p.formato, p.aroma_family, p.stock,
                          p.precio_mayorista, p.precio_venta, p.imagen, p.aromas, p.is_active,
                          p.en_cyber, p.descuento_cyber_pct,
                          p.en_navidad, p.descuento_navidad_pct
                   FROM products p
                   WHERE LOWER(p.sku) = LOWER(%s)
                   LIMIT 1''', [clean_sku])
    product = cur.fetchone()
    if not product:
        return render_template('tienda/404.html'), 404

    # Tracking Views on Storefront
    try:
        cur.execute('''INSERT INTO product_views (sku, views_count)
                       VALUES (%s, 1)
                       ON DUPLICATE KEY UPDATE views_count = views_count + 1''',
                    [product['sku']])
        cur.execute('''UPDATE products
                       SET views_count = COALESCE(views_count, 0) + 1,
                           popularity_score = COALESCE(popularity_score, 0) + 1
                       WHERE sku = %s''', [product['sku']])
    except Exception:
        pass

    _enrich_products([product])

    cur.execute(_tienda_sql() + ' AND p.sku != %s AND p.linea = %s '
                + "ORDER BY (p.imagen IS NOT NULL AND p.imagen != '') DESC, p.popularity_score DESC, (p.precio_venta BETWEEN 25000 AND 80000) DESC, p.stock DESC LIMIT 4",
                [product['sku'], product['linea']])
    relacionados = cur.fetchall()
    if len(relacionados) < 4:
        conds, pats = _genero_sql_conds(product['genero_norm'])
        extra_sql = _tienda_sql() + ' AND p.sku != %s AND p.linea != %s'
        extra_params = [product['sku'], product['linea']]
        if conds:
            extra_sql += ' AND (' + ' OR '.join(conds) + ')'
            extra_params.extend(pats)
        extra_sql += " ORDER BY (p.imagen IS NOT NULL AND p.imagen != '') DESC, p.popularity_score DESC, (p.precio_venta BETWEEN 25000 AND 80000) DESC, p.stock DESC LIMIT %s"
        extra_params.append(4 - len(relacionados))
        cur.execute(extra_sql, extra_params)
        relacionados.extend(cur.fetchall())
    _enrich_products(relacionados)

    product_reviews = []
    prod_reviews_total = 0
    prod_reviews_avg = 0.0
    try:
        cur.execute('''
            SELECT id, product_sku, product_nombre, autor_nombre, autor_ciudad,
                   rating, titulo, comentario, is_verified, created_at
            FROM reviews
            WHERE LOWER(product_sku) = LOWER(%s) AND is_visible = 1
            ORDER BY created_at DESC
            LIMIT 30
        ''', [product['sku']])
        raw_prod_reviews = cur.fetchall() or []
        product_reviews = [r for r in raw_prod_reviews if isinstance(r, dict) and 'autor_nombre' in r and 'rating' in r]
        prod_reviews_total = len(product_reviews)
        if prod_reviews_total > 0:
            prod_reviews_avg = round(sum(int(r['rating']) for r in product_reviews) / prod_reviews_total, 1)
    except Exception:
        product_reviews = []
        prod_reviews_total = 0
        prod_reviews_avg = 0.0

    return render_template('tienda/producto.html', p=product, relacionados=relacionados,
                           product_reviews=product_reviews,
                           prod_reviews_total=prod_reviews_total,
                           prod_reviews_avg=prod_reviews_avg)

@store_bp.route('/api/search')
def api_search():
    q = request.args.get('q', '').strip()
    if not q or len(q) < 2:
        return jsonify({'ok': True, 'direct': [], 'similar': [], 'total': 0})

    db = get_db()
    cur = db.cursor(dictionary=True)

    exact = q
    starts_with = f"{q}%"
    contains = f"%{q}%"

    sql = """
        SELECT p.sku, p.ean, p.nombre, p.linea, p.formato, p.genero, p.aroma_family,
               p.precio_venta, p.imagen, p.en_cyber, p.descuento_cyber_pct,
               p.en_navidad, p.descuento_navidad_pct,
               (
                 CASE 
                   WHEN LOWER(p.sku) = LOWER(%s) OR p.ean = %s THEN 100
                   WHEN LOWER(p.nombre) LIKE LOWER(%s) THEN 80
                   WHEN LOWER(p.linea) LIKE LOWER(%s) THEN 60
                   WHEN LOWER(p.nombre) LIKE LOWER(%s) THEN 40
                   WHEN LOWER(p.aromas) LIKE LOWER(%s) OR LOWER(p.aroma_family) LIKE LOWER(%s) THEN 25
                   ELSE 10
                 END
               ) AS relevance_score
        FROM products p
        WHERE p.is_active = 1 AND p.stock > 0 
          AND (
            p.sku LIKE %s 
            OR (p.ean IS NOT NULL AND p.ean LIKE %s)
            OR p.nombre LIKE %s 
            OR p.linea LIKE %s 
            OR p.aroma_family LIKE %s
            OR p.aromas LIKE %s
          )
        ORDER BY relevance_score DESC, (p.imagen IS NOT NULL) DESC, p.precio_venta DESC
        LIMIT 12
    """

    cur.execute(sql, [
        exact, exact, starts_with, exact, contains, contains, contains,
        contains, contains, contains, contains, contains, contains
    ])
    direct_results = cur.fetchall()

    prefer_navidad = _is_navidad_mode_active()
    for r in direct_results:
        _apply_product_promo(r, prefer_navidad=prefer_navidad)

    # Recomendaciones reactivas de fragancias similares (misma marca o misma familia olfativa)
    similar_results = []
    if direct_results:
        matched_skus = [r['sku'] for r in direct_results]
        families = list({r['aroma_family'] for r in direct_results if r.get('aroma_family')})
        brands = list({r['linea'] for r in direct_results if r.get('linea')})

        similar_conds = []
        similar_params = []

        format_strings = ','.join(['%s'] * len(matched_skus))
        similar_conds.append(f"p.sku NOT IN ({format_strings})")
        similar_params.extend(matched_skus)

        or_conds = []
        if families:
            fam_placeholders = ','.join(['%s'] * len(families))
            or_conds.append(f"p.aroma_family IN ({fam_placeholders})")
            similar_params.extend(families)
        if brands:
            brand_placeholders = ','.join(['%s'] * len(brands))
            or_conds.append(f"p.linea IN ({brand_placeholders})")
            similar_params.extend(brands)

        if or_conds:
            similar_sql = f"""
                SELECT p.sku, p.ean, p.nombre, p.linea, p.formato, p.genero, p.aroma_family,
                       p.precio_venta, p.imagen, p.en_cyber, p.descuento_cyber_pct,
                       p.en_navidad, p.descuento_navidad_pct
                FROM products p
                WHERE p.is_active = 1 AND p.stock > 0
                  AND {' AND '.join(similar_conds)}
                  AND ({' OR '.join(or_conds)})
                ORDER BY (p.imagen IS NOT NULL) DESC, p.precio_venta DESC
                LIMIT 6
            """
            cur.execute(similar_sql, similar_params)
            similar_results = cur.fetchall()

            for sr in similar_results:
                _apply_product_promo(sr, prefer_navidad=prefer_navidad)

    return jsonify({
        'ok': True,
        'direct': direct_results,
        'similar': similar_results,
        'total': len(direct_results),
        'query': q
    })

def _validate_coupon_logic(cur, codigo, subtotal, customer_id=None):
    codigo = (codigo or '').strip().upper()
    if not codigo:
        return False, 'Debes ingresar un código de cupón.', None

    cur.execute('SELECT * FROM coupons WHERE codigo = %s', [codigo])
    c = cur.fetchone()
    if not c:
        return False, 'El cupón ingresado no existe.', None

    if not c.get('is_active'):
        return False, 'Este cupón no se encuentra activo.', None

    now = datetime.now()
    valido_desde = c.get('valido_desde')
    valido_hasta = c.get('valido_hasta')
    if valido_desde and now < valido_desde:
        return False, 'Este cupón aún no está vigente.', None
    if valido_hasta and now > valido_hasta:
        return False, 'Este cupón ha expirado.', None

    limite_usos = c.get('limite_usos')
    usos_actuales = c.get('usos_actuales') or 0
    if limite_usos is not None and usos_actuales >= limite_usos:
        return False, 'Este cupón ha alcanzado el límite máximo de usos.', None

    if c.get('solo_registrados') and not customer_id:
        return False, 'Debes registrarte o iniciar sesión en Club Siyash para usar este cupón exclusivo.', None

    coupon_customer_id = c.get('customer_id')
    if coupon_customer_id is not None:
        if not customer_id:
            return False, 'Debes iniciar sesión con tu cuenta para usar este cupón exclusivo.', None
        if int(customer_id) != int(coupon_customer_id):
            return False, 'Este cupón exclusivo no pertenece a tu cuenta.', None
        cur.execute('SELECT COUNT(*) AS cnt FROM coupon_usages WHERE coupon_id = %s AND customer_id = %s',
                    [c['id'], customer_id])
        if cur.fetchone()['cnt'] > 0:
            return False, 'Ya has utilizado este cupón exclusivo anteriormente.', None

    minimo_compra = c.get('minimo_compra') or 0
    if subtotal < minimo_compra:
        minimo_fmt = f"${minimo_compra:,}".replace(',', '.')
        return False, f'El monto mínimo de compra para este cupón es de {minimo_fmt} CLP.', None

    tipo = c.get('tipo')
    valor = int(c.get('valor') or 0)
    if tipo == 'porcentaje':
        descuento = int(round(subtotal * (valor / 100.0)))
    elif tipo == 'monto_fijo':
        descuento = min(subtotal, valor)
    else:
        descuento = 0

    descuento = max(0, min(subtotal, descuento))
    total_final = max(0, subtotal - descuento)

    result_data = {
        'ok': True,
        'codigo': c['codigo'],
        'tipo': tipo,
        'valor': valor,
        'descuento': descuento,
        'total_final': total_final
    }
    return True, result_data, c

@store_bp.route('/api/cupon/validar', methods=['POST'])
@csrf.exempt
def api_cupon_validar():
    data = request.get_json(force=True, silent=True) or {}
    codigo = data.get('codigo')
    try:
        subtotal = int(data.get('subtotal', 0))
    except (ValueError, TypeError):
        subtotal = 0

    customer_id = session.get('customer_id')
    db = get_db()
    cur = db.cursor(dictionary=True)
    ok, res, _ = _validate_coupon_logic(cur, codigo, subtotal, customer_id)
    if not ok:
        return jsonify({'ok': False, 'error': res}), 400
    return jsonify(res)

@store_bp.route('/api/pedido', methods=['POST'])
@csrf.exempt
def api_pedido():
    data = request.get_json(force=True, silent=True) or {}
    nombre = (data.get('nombre') or '').strip()
    telefono = (data.get('telefono') or '').strip()
    items = data.get('items') or []

    if not nombre or not telefono:
        return jsonify({'ok': False, 'error': 'Nombre y teléfono son obligatorios'}), 400
    if not isinstance(items, list) or not items:
        return jsonify({'ok': False, 'error': 'El carrito está vacío'}), 400

    prefer_navidad = _is_navidad_mode_active()
    db = get_db()
    autocommit = db.autocommit
    db.autocommit = False
    try:
        cur = db.cursor(dictionary=True)
        aggregated_items = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            sku = str(it.get('sku') or '').strip()
            if not sku:
                continue
            try:
                qty = min(99, max(1, int(it.get('qty') or 1)))
            except (TypeError, ValueError):
                qty = 1
            sku_key = sku.upper()
            aggregated_items[sku_key] = min(99, aggregated_items.get(sku_key, 0) + qty)

        final_items = []
        errors = []
        for sku, qty in aggregated_items.items():
            cur.execute('''SELECT sku, nombre, linea, stock, precio_venta,
                                  en_cyber, descuento_cyber_pct,
                                  en_navidad, descuento_navidad_pct
                           FROM products
                           WHERE sku = %s AND is_active = 1 AND stock > 0''',
                        [sku])
            row = cur.fetchone()
            if not row:
                errors.append(f'{sku}: producto no disponible')
                continue
            if int(row['stock']) < qty:
                errors.append(f"{row['nombre']}: quedan {row['stock']} unidades")
                continue
            _apply_product_promo(row, prefer_navidad=prefer_navidad)
            unit_price = int(row['precio_venta'])
            final_items.append({'sku': row['sku'], 'nombre': row['nombre'],
                                'linea': row['linea'], 'precio': unit_price,
                                'qty': qty})

        if errors:
            db.rollback()
            return jsonify({'ok': False, 'error': ' · '.join(errors)}), 400
        if not final_items:
            db.rollback()
            return jsonify({'ok': False, 'error': 'Carrito vacío o sin stock'}), 400

        customer_id = session.get('customer_id')
        codigo_canje = str(data.get('codigo_canje') or '').strip().upper()
        valid_redemption = None

        if codigo_canje:
            if not customer_id:
                db.rollback()
                return jsonify({'ok': False, 'error': 'Debes iniciar sesión como cliente para canjear un código de regalo.'}), 400
            cur.execute(
                '''SELECT crr.id, crr.reward_id, r.nombre 
                   FROM customer_reward_redemptions crr
                   JOIN rewards r ON r.id = crr.reward_id
                   WHERE crr.codigo_canje = %s AND crr.customer_id = %s AND crr.estado = 'disponible' ''',
                [codigo_canje, customer_id]
            )
            valid_redemption = cur.fetchone()
            if not valid_redemption:
                db.rollback()
                return jsonify({'ok': False, 'error': 'El código de regalo ingresado no es válido o ya fue utilizado.'}), 400

            final_items.append({
                'sku': f"REW-{valid_redemption['reward_id']}",
                'nombre': f"🎁 PREMIO: {valid_redemption['nombre']} (Cupón: {codigo_canje})",
                'linea': 'Club Siyash',
                'precio': 0,
                'qty': 1
            })

        subtotal = sum(i['precio'] * i['qty'] for i in final_items)
        cupon_codigo = str(data.get('cupon_codigo') or '').strip().upper()
        descuento = 0
        coupon_obj = None

        if cupon_codigo:
            ok, res, c_obj = _validate_coupon_logic(cur, cupon_codigo, subtotal, customer_id)
            if not ok:
                db.rollback()
                return jsonify({'ok': False, 'error': res}), 400
            descuento = res['descuento']
            coupon_obj = c_obj
            total = max(0, subtotal - descuento)
        else:
            total = subtotal

        items_json = json.dumps(final_items, ensure_ascii=False)
        email = session.get('customer_email') or (data.get('email') or '').strip().lower() or None

        # Solicitud vía WhatsApp: queda pendiente de pago hasta confirmación administrativa.
        # No acredita puntos ni entra a /admin/envios hasta que el pago sea confirmado.
        cur.execute('''INSERT INTO orders (
                           link_token, customer_id, nombre, telefono, email,
                           items_json, total, puntos_ganados, cupon_codigo, descuento,
                           status, payment_status, payment_method, dispatch_stage
                       )
                       VALUES (%s, %s, %s, %s, %s, %s, %s, 0, %s, %s, 'nuevo', 'pendiente', 'whatsapp', 'pendiente_pago')''',
                    ['WHATSAPP', customer_id, nombre, telefono, email, items_json, total, cupon_codigo or None, descuento])
        order_id = cur.lastrowid

        barcode_val = f"SIY-ORD-{int(order_id):06d}"
        cur.execute('UPDATE orders SET barcode_val = %s WHERE id = %s', [barcode_val, order_id])
        
        if valid_redemption:
            cur.execute(
                "UPDATE customer_reward_redemptions SET estado = 'aplicado_en_pedido', order_id = %s WHERE id = %s",
                [order_id, valid_redemption['id']]
            )

        if coupon_obj:
            cur.execute('UPDATE coupons SET usos_actuales = usos_actuales + 1 WHERE id = %s', [coupon_obj['id']])
            cur.execute('''INSERT INTO coupon_usages (coupon_id, customer_id, order_id, descuento_aplicado)
                           VALUES (%s, %s, %s, %s)''',
                        [coupon_obj['id'], customer_id, order_id, descuento])

        for i in final_items:
            if not str(i['sku']).startswith('REW-'):
                cur.execute('''UPDATE products
                               SET stock = stock - %s,
                                   sales_count = COALESCE(sales_count, 0) + %s,
                                   popularity_score = COALESCE(popularity_score, 0) + (%s * 20)
                               WHERE sku = %s AND stock >= %s''',
                            [i['qty'], i['qty'], i['qty'], i['sku'], i['qty']])
                if cur.rowcount == 0:
                    db.rollback()
                    return jsonify({'ok': False, 'error': f"{i['nombre']}: stock insuficiente"}), 409
            
        db.commit()

        log_event(
            category='cliente',
            action='cliente.order_created',
            details=f'Pedido WhatsApp #{order_id} ({len(final_items)} ítem(s), total ${total})',
            severity='success',
            actor_type='cliente' if customer_id else 'anon',
            actor_id=customer_id,
            actor_name=email or nombre,
            target=f'order #{order_id}',
        )

        wa_lines = [f"Hola Siyash! Acabo de registrar mi solicitud #{order_id} a nombre de {nombre}:"]
        for it in final_items:
            line_total_fmt = f"${it['precio'] * it['qty']:,}".replace(',', '.')
            wa_lines.append(f"- {it['qty']}x {it['nombre']} ({line_total_fmt})")
        if descuento > 0 and cupon_codigo:
            desc_fmt = f"${descuento:,}".replace(',', '.')
            wa_lines.append(f"Cupón {cupon_codigo}: -{desc_fmt}")
        total_fmt = f"${total:,}".replace(',', '.')
        wa_lines.append(f"Total: {total_fmt} CLP")
        wa_lines.append("Quedo atento(a) para coordinar el pago y despacho.")
        whatsapp_url = f"https://wa.me/56966677525?text={urllib.parse.quote(chr(10).join(wa_lines))}"

        if session.get('customer_email'):
            try:
                from ..mailer import send_order_placed_email
                send_order_placed_email(session['customer_email'], {
                    'id': order_id,
                    'nombre': nombre,
                    'items': final_items,
                    'subtotal': subtotal,
                    'descuento': descuento,
                    'cupon_codigo': cupon_codigo,
                    'total': total
                })
            except Exception as e:
                print(f"[STORE ERROR] Error al enviar correo de pedido realizado: {e}")

        return jsonify({
            'ok': True,
            'order_id': order_id,
            'total': total,
            'whatsapp_url': whatsapp_url,
            'msg': 'Solicitud registrada como pendiente de pago'
        })
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500
    finally:
        db.autocommit = autocommit


@store_bp.route('/api/checkout-shopify', methods=['POST'])
@csrf.exempt
def api_checkout_shopify():
    import os, urllib.request, json
    data = request.get_json(force=True, silent=True) or {}
    items = data.get('items') or []
    if not items or not isinstance(items, list):
        return jsonify({'ok': False, 'error': 'El carrito está vacío'}), 400

    db = get_db()
    cur = db.cursor(dictionary=True)
    
    # Get Shopify shop domain
    cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'shopify_shop'")
    s_row = cur.fetchone()
    shop = (s_row['setting_value'] if s_row else os.environ.get('SHOPIFY_SHOP', 'dcw11w-0p.myshopify.com')).replace('https://', '').replace('http://', '').strip('/')
    if not shop:
        shop = 'dcw11w-0p.myshopify.com'
    
    # Get Access Token to fetch variants or create products if needed
    cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'shopify_access_token'")
    t_row = cur.fetchone()
    token = (t_row['setting_value'] if t_row else None) or os.environ.get('SHOPIFY_ACCESS_TOKEN')

    # Aggregate quantities by case-insensitive SKU first (prevents duplicate cart line bypass)
    aggregated_items = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        sku = str(it.get('sku') or '').strip()
        if not sku:
            continue
        try:
            qty = max(1, min(99, int(it.get('qty') or 1)))
        except (TypeError, ValueError):
            qty = 1
        sku_key = sku.upper()
        aggregated_items[sku_key] = min(99, aggregated_items.get(sku_key, 0) + qty)

    if not aggregated_items:
        return jsonify({'ok': False, 'error': 'El carrito está vacío'}), 400

    # Validate active status & stock, and collect variant IDs
    cart_lines = []
    missing_skus = []
    sku_to_qty = {}

    for sku_key, qty in aggregated_items.items():
        cur.execute(
            "SELECT sku, nombre, stock, is_active, shopify_variant_id FROM products WHERE sku = %s",
            [sku_key]
        )
        p = cur.fetchone()
        if not p:
            return jsonify({
                'ok': False,
                'error': f"'{sku_key}' ya no está disponible actualmente. Actualiza tu selección para continuar."
            }), 409

        canonical_sku = str(p.get('sku') or sku_key).strip()
        sku_to_qty[canonical_sku] = qty
        is_active_val = int(p.get('is_active') or 0)
        stock_val = int(p.get('stock') or 0)
        if is_active_val != 1 or stock_val < qty:
            prod_name = p.get('nombre') or canonical_sku
            if is_active_val != 1 or stock_val <= 0:
                msg = f"'{prod_name}' ya no está disponible actualmente. Actualiza tu selección para continuar."
            else:
                msg = f"'{prod_name}' no cuenta con suficiente stock ({stock_val} disponible(s)). Actualiza tu selección para continuar."
            return jsonify({'ok': False, 'error': msg}), 409

        variant_id = p.get('shopify_variant_id')
        if variant_id:
            cart_lines.append(f"{variant_id}:{qty}")
        else:
            missing_skus.append(canonical_sku)

    # 1. If any SKUs are missing variant_id, query Shopify's public products.json (works without token!)
    if missing_skus:
        sku_map = {}
        for page in (1, 2, 3, 4):
            try:
                pub_url = f"https://{shop}/products.json?limit=250&page={page}"
                req = urllib.request.Request(pub_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    res_data = json.loads(resp.read().decode())
                    prods = res_data.get('products', [])
                    if not prods:
                        break
                    for prod in prods:
                        for v in prod.get('variants', []):
                            v_sku = v.get('sku')
                            if v_sku:
                                sku_map[v_sku.strip().upper()] = str(v.get('id'))
            except Exception:
                break

        for sku in list(missing_skus):
            vid = sku_map.get(sku.upper())
            if vid:
                cur.execute("UPDATE products SET shopify_variant_id = %s WHERE sku = %s", [vid, sku])
                db.commit()
                cart_lines.append(f"{vid}:{sku_to_qty.get(sku, 1)}")
                missing_skus.remove(sku)

    # 2. If SKUs are STILL missing and we have an Admin API token, auto-create the missing products in Shopify
    if missing_skus and token:
        for sku in list(missing_skus):
            cur.execute("SELECT sku, nombre, linea, precio_venta, imagen FROM products WHERE sku = %s", [sku])
            p = cur.fetchone()
            if not p or not p.get('precio_venta'):
                continue
            try:
                payload = {
                    "product": {
                        "title": p['nombre'],
                        "vendor": p['linea'] or "Siyash",
                        "product_type": "Perfume",
                        "status": "active",
                        "published_scope": "global",
                        "variants": [{
                            "sku": sku,
                            "price": str(p['precio_venta']),
                            "requires_shipping": True
                        }]
                    }
                }
                if p.get('imagen') and str(p['imagen']).startswith('http'):
                    payload["product"]["images"] = [{"src": p['imagen']}]
                post_req = urllib.request.Request(
                    f"https://{shop}/admin/api/2024-01/products.json",
                    data=json.dumps(payload).encode('utf-8'),
                    headers={
                        "Content-Type": "application/json",
                        "X-Shopify-Access-Token": token
                    }
                )
                with urllib.request.urlopen(post_req, timeout=6) as post_resp:
                    created = json.loads(post_resp.read().decode())
                    new_vid = str(created['product']['variants'][0]['id'])
                    cur.execute("UPDATE products SET shopify_variant_id = %s WHERE sku = %s", [new_vid, sku])
                    db.commit()
                    cart_lines.append(f"{new_vid}:{sku_to_qty.get(sku, 1)}")
                    missing_skus.remove(sku)
            except Exception:
                pass

    if not cart_lines:
        return jsonify({
            'ok': False,
            'error': 'Los productos de tu selección aún se están sincronizando con Shopify. Por favor utiliza la opción de WhatsApp temporalmente mientras finaliza la sincronización.'
        }), 400

    checkout_params = []
    user_cupon_codigo = str(data.get('cupon_codigo') or '').strip().upper()
    cupon_codigo = user_cupon_codigo
    if user_cupon_codigo:
        cur.execute('SELECT * FROM coupons WHERE codigo = %s', [user_cupon_codigo])
        c_row = cur.fetchone()
        if c_row:
            if not c_row.get('is_active'):
                return jsonify({'ok': False, 'error': 'Este cupón no se encuentra activo.'}), 400
            now_dt = datetime.now()
            if c_row.get('valido_desde') and now_dt < c_row['valido_desde']:
                return jsonify({'ok': False, 'error': 'Este cupón aún no está vigente.'}), 400
            if c_row.get('valido_hasta') and now_dt > c_row['valido_hasta']:
                return jsonify({'ok': False, 'error': 'Este cupón ha expirado.'}), 400
            if c_row.get('limite_usos') is not None and (c_row.get('usos_actuales') or 0) >= c_row['limite_usos']:
                return jsonify({'ok': False, 'error': 'Este cupón ha alcanzado el límite máximo de usos.'}), 400
            sess_cid = session.get('customer_id')
            if c_row.get('solo_registrados') and not sess_cid:
                return jsonify({'ok': False, 'error': 'Debes registrarte o iniciar sesión en Club Siyash para usar este cupón exclusivo.'}), 400
            if c_row.get('customer_id') is not None:
                if not sess_cid:
                    return jsonify({'ok': False, 'error': 'Debes iniciar sesión con tu cuenta para usar este cupón exclusivo.'}), 400
                if int(sess_cid) != int(c_row['customer_id']):
                    return jsonify({'ok': False, 'error': 'Este cupón exclusivo no pertenece a tu cuenta.'}), 400
    if not cupon_codigo:
        from ..db import _get_incluir_envio
        if _get_incluir_envio(db):
            cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'shopify_free_shipping_auto_id'")
            auto_row = cur.fetchone()
            has_auto = bool(auto_row and auto_row.get('setting_value'))
            if not has_auto:
                cupon_codigo = 'ENVIOGRATIS'
    if cupon_codigo:
        checkout_params.append(f"discount={urllib.parse.quote(cupon_codigo)}")

    customer_email = session.get('customer_email') or str(data.get('email') or '').strip().lower()
    if customer_email:
        checkout_params.append(f"checkout[email]={urllib.parse.quote(customer_email)}")

    checkout_url = f"https://{shop}/cart/{','.join(cart_lines)}"
    if checkout_params:
        checkout_url += f"?{'&'.join(checkout_params)}"
    return jsonify({'ok': True, 'checkout_url': checkout_url})


@store_bp.route('/pedido/<int:order_id>/boleta')
def descargar_boleta_pedido(order_id):
    """Descarga de la Boleta Electrónica PDF oficial."""
    from flask import Response, abort
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute("SELECT * FROM orders WHERE id = %s", [order_id])
    order = cur.fetchone()
    if not order:
        abort(404)

    # Verificación de permisos: dueño del pedido o sesión admin
    customer_id = session.get('customer_id')
    user_id = session.get('user_id')
    if not user_id and order.get('customer_id') and order['customer_id'] != customer_id:
        abort(403)

    items = []
    if order.get('items_json'):
        try:
            items = json.loads(order['items_json'])
        except Exception:
            items = []

    is_shopify = (
        order.get('payment_method') == 'shopify'
        or str(order.get('link_token') or '').startswith('SHOPIFY-')
    )
    shopify_num = order.get('shopify_order_number') or ''
    payment_gateway = str(order.get('payment_gateway') or '').strip()
    if is_shopify:
        if payment_gateway and payment_gateway != 'Shopify Online':
            metodo_pago = f"{payment_gateway} ({shopify_num})" if shopify_num else payment_gateway
        else:
            metodo_pago = f"Shopify Online ({shopify_num})" if shopify_num else 'Shopify Online'
    else:
        metodo_pago = 'WhatsApp / Transferencia'

    payment_status = order.get('payment_status')
    if not payment_status:
        payment_status = 'pagado' if order.get('status') in ('pagado', 'procesando', 'completado') else 'pendiente'

    order_data = {
        'id': order['id'],
        'nombre': order.get('nombre') or 'Cliente Siyash',
        'telefono': order.get('telefono') or '',
        'email': order.get('email') or session.get('customer_email') or 'contacto@siyash.cl',
        'total': order.get('total') or 0,
        'descuento': order.get('descuento') or 0,
        'cupon_codigo': order.get('cupon_codigo') or '',
        'puntos_ganados': order.get('puntos_ganados') or 0,
        'fecha': order['created_at'].strftime("%d/%m/%Y %H:%M") if order.get('created_at') else None,
        'status': order.get('status') or 'nuevo',
        'payment_status': payment_status,
        'payment_method': order.get('payment_method') or ('shopify' if is_shopify else 'whatsapp'),
        'shopify_order_number': shopify_num,
        'shopify_confirmation_number': order.get('shopify_confirmation_number') or '',
        'shopify_payment_id': order.get('shopify_payment_id') or '',
        'payment_gateway': payment_gateway,
        'refund_status': order.get('refund_status') or '',
        'refund_amount': int(order.get('refund_amount') or 0),
        'metodo_pago': metodo_pago,
        'items': items
    }

    from ..boleta import generate_boleta_pdf
    pdf_bytes = generate_boleta_pdf(order_data)

    filename = f"Boleta_Siyash_{order_id:06d}.pdf"
    return Response(
        pdf_bytes,
        mimetype='application/pdf',
        headers={'Content-Disposition': f'inline; filename="{filename}"'}
    )


def _verify_shopify_webhook_hmac(db):
    """
    Valida la firma X-Shopify-Hmac-Sha256 (fail-closed si no hay secreto configurado)
    y parsea el cuerpo JSON.
    Retorna: (ok, payload_or_None, error_response_or_None, status_code).
    """
    import hmac
    import hashlib
    import base64
    import logging

    logger = logging.getLogger('siyash.shopify.webhook')
    data_raw = request.get_data()

    cur = db.cursor(dictionary=True)
    secrets_to_check = []
    for env_key in ('SHOPIFY_WEBHOOK_SECRET', 'SHOPIFY_CLIENT_SECRET'):
        val = (os.environ.get(env_key) or '').strip()
        if val and val not in secrets_to_check:
            secrets_to_check.append(val)

    try:
        cur.execute(
            "SELECT setting_value FROM settings WHERE setting_key IN ('shopify_webhook_secret', 'shopify_client_secret')"
        )
        for row in (cur.fetchall() or []):
            val = (row.get('setting_value') or '').strip()
            if val and val not in secrets_to_check:
                secrets_to_check.append(val)
    except Exception as e:
        logger.warning(f"[SHOPIFY WEBHOOK] No se pudieron leer secretos desde settings: {e}")

    hmac_header = (request.headers.get('X-Shopify-Hmac-Sha256') or '').strip()
    if not secrets_to_check:
        logger.error("[SHOPIFY WEBHOOK] Rechazado (fail-closed): no hay secreto configurado (SHOPIFY_WEBHOOK_SECRET / SHOPIFY_CLIENT_SECRET)")
        log_event(
            category='mitigacion',
            action='mitigation.webhook_hmac_failed',
            details='Webhook rechazado (fail-closed): secreto Shopify no configurado',
            severity='danger',
            actor_type='anon',
            target=request.path,
        )
        return False, None, jsonify({'ok': False, 'error': 'Webhook secret no configurado'}), 401

    if not hmac_header:
        logger.warning("[SHOPIFY WEBHOOK] Rechazado: falta cabecera X-Shopify-Hmac-Sha256")
        log_event(
            category='mitigacion',
            action='mitigation.webhook_hmac_failed',
            details='Webhook rechazado: falta cabecera X-Shopify-Hmac-Sha256',
            severity='danger',
            actor_type='anon',
            target=request.path,
        )
        return False, None, jsonify({'ok': False, 'error': 'HMAC faltante'}), 401

    hmac_header_bytes = hmac_header.encode('utf-8')
    valid_hmac = False
    for secret in secrets_to_check:
        digest = hmac.new(secret.encode('utf-8'), data_raw, hashlib.sha256).digest()
        computed_hmac_bytes = base64.b64encode(digest)
        if hmac.compare_digest(computed_hmac_bytes, hmac_header_bytes):
            valid_hmac = True
            break
    if not valid_hmac:
        logger.warning("[SHOPIFY WEBHOOK] Rechazado: firma HMAC inválida")
        log_event(
            category='mitigacion',
            action='mitigation.webhook_hmac_failed',
            details='Webhook rechazado: firma HMAC inválida',
            severity='danger',
            actor_type='anon',
            target=request.path,
        )
        return False, None, jsonify({'ok': False, 'error': 'HMAC inválido'}), 401

    try:
        payload = json.loads(data_raw.decode('utf-8'))
    except Exception:
        return False, None, jsonify({'ok': False, 'error': 'JSON inválido'}), 400

    if not isinstance(payload, dict):
        return False, None, jsonify({'ok': False, 'error': 'Payload JSON inválido'}), 400

    return True, payload, None, 200


@store_bp.route('/api/webhooks/shopify/order-paid', methods=['POST'])
@csrf.exempt
@limiter.exempt
def shopify_webhook_order_paid():
    """
    Webhook que recibe notificación de Shopify cuando una orden es pagada.
    1. Verifica HMAC contra SHOPIFY_WEBHOOK_SECRET, SHOPIFY_CLIENT_SECRET y settings.
    2. Ingesta la orden de forma idempotente (con dirección, stock, puntos, confirmación y pasarela).
    3. En segundo plano enriquece transacciones/riesgo/eventos y envía boleta PDF si es nueva.
    """
    import logging

    logger = logging.getLogger('siyash.shopify.webhook')
    db = get_db()
    ok_hmac, payload, err_resp, err_code = _verify_shopify_webhook_hmac(db)
    if not ok_hmac:
        return err_resp, err_code

    cur = db.cursor(dictionary=True)
    from ..shopify_api import ingest_shopify_order
    local_order_id, created, email_ctx = ingest_shopify_order(cur, payload, send_email=True)
    if hasattr(db, 'commit'):
        db.commit()

    shopify_order_id = str(payload.get('id') or '').strip()
    log_event(
        category='sistema',
        action='sistema.webhook_order-paid',
        details=f'Shopify #{shopify_order_id} -> local #{local_order_id} (created={bool(created)})',
        severity='success',
        actor_type='system',
        actor_name='shopify_webhook',
        target=f'order #{local_order_id}' if local_order_id else f'shopify:{shopify_order_id}',
    )
    if local_order_id and (shopify_order_id or (created and email_ctx and email_ctx.get('email'))):
        app_obj = current_app._get_current_object()

        def _enrich_and_notify_async(flask_app, oid, sh_oid, order_payload, is_new, ctx):
            try:
                with flask_app.app_context():
                    if oid and sh_oid:
                        try:
                            from ..shopify_api import enrich_local_shopify_order
                            bg_db = get_db()
                            enr_res = enrich_local_shopify_order(oid, sh_oid, payload=order_payload, db=bg_db)
                            enr = (enr_res or {}).get('enrichment') or {}
                            if ctx is not None:
                                if enr.get('payment_id') and not ctx.get('shopify_payment_id'):
                                    ctx['shopify_payment_id'] = enr['payment_id']
                                if enr.get('gateway') and (not ctx.get('payment_gateway') or ctx.get('payment_gateway') == 'Shopify Online'):
                                    ctx['payment_gateway'] = enr['gateway']
                                    ctx['metodo_pago'] = enr['gateway']
                        except Exception as enr_err:
                            logger.warning(f"[SHOPIFY WEBHOOK] Error enriqueciendo orden #{oid}: {enr_err}")

                    if is_new and ctx and ctx.get('email'):
                        try:
                            from ..mailer import send_order_confirmation_email
                            send_order_confirmation_email(ctx['email'], ctx, attach_boleta=True)
                        except Exception as mail_err:
                            logger.warning(f"[SHOPIFY WEBHOOK ERROR] Error al enviar confirmación con boleta: {mail_err}")
            except Exception as e:
                logger.warning(f"[SHOPIFY WEBHOOK ERROR] Error en hilo post-webhook order-paid: {e}")

        t = threading.Thread(
            target=_enrich_and_notify_async,
            args=(app_obj, local_order_id, shopify_order_id, payload, bool(created), email_ctx),
            daemon=True,
        )
        t.start()

    return jsonify({'ok': True, 'local_order_id': local_order_id, 'created': bool(created)})


@store_bp.route('/api/webhooks/shopify/order-updated', methods=['POST'])
@csrf.exempt
@limiter.exempt
def shopify_webhook_order_updated():
    """
    Webhook que recibe actualizaciones de órdenes desde Shopify (orders/updated):
    reembolsos, cancelaciones, cambios de estado financiero o cumplimiento.
    """
    import logging

    logger = logging.getLogger('siyash.shopify.webhook')
    db = get_db()
    ok_hmac, payload, err_resp, err_code = _verify_shopify_webhook_hmac(db)
    if not ok_hmac:
        return err_resp, err_code

    shopify_order_id = str(payload.get('id') or '').strip()
    if not shopify_order_id:
        return jsonify({'ok': True, 'ignored': True, 'reason': 'missing_order_id'})

    financial_status = str(payload.get('financial_status') or '').strip().lower()
    link_token = f"SHOPIFY-{shopify_order_id}"

    cur = db.cursor(dictionary=True)
    cur.execute(
        "SELECT id FROM orders WHERE shopify_order_id = %s OR link_token = %s LIMIT 1",
        [shopify_order_id, link_token]
    )
    existing = cur.fetchone()

    if not existing and financial_status not in ('paid', 'partially_refunded', 'refunded', 'voided'):
        return jsonify({'ok': True, 'ignored': True, 'reason': 'unpaid_order'})

    from ..shopify_api import ingest_shopify_order
    local_order_id, created, _ = ingest_shopify_order(cur, payload, send_email=False)
    if hasattr(db, 'commit'):
        db.commit()

    log_event(
        category='sistema',
        action='sistema.webhook_order-updated',
        details=f'Shopify #{shopify_order_id} ({financial_status}) -> local #{local_order_id}',
        severity='success',
        actor_type='system',
        actor_name='shopify_webhook',
        target=f'order #{local_order_id}' if local_order_id else f'shopify:{shopify_order_id}',
    )

    if local_order_id:
        app_obj = current_app._get_current_object()

        def _enrich_updated_async(flask_app, oid, sh_oid, order_payload):
            try:
                with flask_app.app_context():
                    from ..shopify_api import enrich_local_shopify_order
                    enrich_local_shopify_order(oid, sh_oid, payload=order_payload, db=get_db())
            except Exception as e:
                logger.warning(f"[SHOPIFY WEBHOOK] Error enriqueciendo orden actualizada #{oid}: {e}")

        t = threading.Thread(
            target=_enrich_updated_async,
            args=(app_obj, local_order_id, shopify_order_id, payload),
            daemon=True,
        )
        t.start()

    return jsonify({'ok': True, 'local_order_id': local_order_id, 'created': bool(created)})


@store_bp.route('/api/webhooks/shopify/refund-created', methods=['POST'])
@csrf.exempt
@limiter.exempt
def shopify_webhook_refund_created():
    """
    Webhook que recibe creación de reembolsos desde Shopify (refunds/create):
    actualiza de inmediato refund_status/refund_amount y refresca en segundo plano
    la orden completa + transacciones + eventos desde Shopify.
    """
    import logging

    logger = logging.getLogger('siyash.shopify.webhook')
    db = get_db()
    ok_hmac, payload, err_resp, err_code = _verify_shopify_webhook_hmac(db)
    if not ok_hmac:
        return err_resp, err_code

    shopify_order_id = str(payload.get('order_id') or '').strip()
    if not shopify_order_id:
        return jsonify({'ok': True, 'ignored': True, 'reason': 'missing_order_id'})

    link_token = f"SHOPIFY-{shopify_order_id}"
    cur = db.cursor(dictionary=True)
    cur.execute(
        """SELECT id, total, refund_status, refund_amount, shopify_financial_status, status, payment_status
           FROM orders
           WHERE shopify_order_id = %s OR link_token = %s
           LIMIT 1""",
        [shopify_order_id, link_token]
    )
    local_order = cur.fetchone()
    if not local_order:
        return jsonify({'ok': True, 'ignored': True, 'reason': 'order_not_found'})

    from ..shopify_api import _compute_refund_telemetry
    existing_fin = str(local_order.get('shopify_financial_status') or 'paid').strip().lower()
    existing_refund_amt = int(local_order.get('refund_amount') or 0)
    order_total = int(local_order.get('total') or 0)

    payload_refund_status, payload_refund_amt = _compute_refund_telemetry(
        {'financial_status': existing_fin, 'refunds': [payload]},
        transactions=payload.get('transactions') or [],
        financial_status_override=existing_fin,
    )

    immediate_amount = max(existing_refund_amt, payload_refund_amt)
    if payload_refund_status == 'pending':
        immediate_status = 'pending'
    elif payload_refund_status == 'failed':
        immediate_status = 'failed'
    elif immediate_amount > 0:
        if order_total > 0 and immediate_amount >= order_total:
            immediate_status = 'refunded'
        else:
            immediate_status = 'partial'
    else:
        immediate_status = local_order.get('refund_status') or 'none'

    if immediate_status == 'refunded':
        cur.execute(
            """UPDATE orders
               SET refund_status = 'refunded',
                   refund_amount = %s,
                   shopify_financial_status = 'refunded',
                   status = 'cancelado',
                   payment_status = 'reembolsado',
                   dispatch_stage = 'cancelado'
               WHERE id = %s""",
            [immediate_amount, local_order['id']]
        )
    else:
        cur.execute(
            """UPDATE orders
               SET refund_status = %s,
                   refund_amount = %s
               WHERE id = %s""",
            [immediate_status, immediate_amount, local_order['id']]
        )

    if hasattr(db, 'commit'):
        db.commit()

    log_event(
        category='sistema',
        action='sistema.webhook_refund-created',
        details=f'Shopify #{shopify_order_id} -> local #{local_order["id"]} ({immediate_status}, ${immediate_amount})',
        severity='success',
        actor_type='system',
        actor_name='shopify_webhook',
        target=f'order #{local_order["id"]}',
    )

    app_obj = current_app._get_current_object()

    def _refresh_after_refund_async(flask_app, oid, sh_oid):
        try:
            with flask_app.app_context():
                from ..shopify_api import enrich_local_shopify_order
                enrich_local_shopify_order(oid, sh_oid, payload=None, db=get_db(), fetch_order=True)
        except Exception as e:
            logger.warning(f"[SHOPIFY WEBHOOK] Error refrescando orden #{oid} tras refund-created: {e}")

    t = threading.Thread(
        target=_refresh_after_refund_async,
        args=(app_obj, local_order['id'], shopify_order_id),
        daemon=True,
    )
    t.start()

    return jsonify({
        'ok': True,
        'local_order_id': local_order['id'],
        'refund_status': immediate_status,
        'refund_amount': immediate_amount,
    })


# ==============================================================================
# RESEÑAS PÚBLICAS & INVITACIONES SIN CUENTA
# ==============================================================================

def _check_review_invite(invite):
    if not invite:
        return False, 'Este enlace de invitación no existe o ya no está disponible.'
    if int(invite.get('is_active') or 0) != 1:
        return False, 'Este enlace de invitación fue desactivado.'
    max_uses = int(invite.get('max_uses') if invite.get('max_uses') is not None else 1)
    uses_count = int(invite.get('uses_count') or 0)
    if max_uses > 0 and uses_count >= max_uses:
        return False, 'Este enlace de invitación ya fue utilizado.'
    return True, None


def _get_active_products_for_reviews(cur):
    try:
        cur.execute('''
            SELECT sku, nombre, linea
            FROM products
            WHERE is_active = 1
            ORDER BY linea, nombre
            LIMIT 500
        ''')
        return cur.fetchall() or []
    except Exception:
        return []


@store_bp.route('/resenas', methods=['GET'])
def tienda_resenas():
    rating_raw = (request.args.get('rating') or '').strip()
    rating_filter = None
    if rating_raw:
        try:
            r_val = int(rating_raw)
            if 1 <= r_val <= 5:
                rating_filter = r_val
        except ValueError:
            rating_filter = None

    sku_filter = (request.args.get('sku') or '').strip()

    db = get_db()
    cur = db.cursor(dictionary=True)

    conds = ['is_visible = 1']
    params = []
    if rating_filter is not None:
        conds.append('rating = %s')
        params.append(rating_filter)
    if sku_filter:
        conds.append('LOWER(product_sku) = LOWER(%s)')
        params.append(sku_filter)

    cur.execute(f'''
        SELECT id, product_sku, product_nombre, autor_nombre, autor_ciudad,
               rating, titulo, comentario, is_verified, source, created_at
        FROM reviews
        WHERE {' AND '.join(conds)}
        ORDER BY created_at DESC, id DESC
        LIMIT 100
    ''', params)
    reviews = cur.fetchall() or []

    rating_dist = {5: 0, 4: 0, 3: 0, 2: 0, 1: 0}
    cur.execute('''
        SELECT rating, COUNT(*) AS cnt
        FROM reviews
        WHERE is_visible = 1
        GROUP BY rating
    ''')
    dist_rows = cur.fetchall() or []
    for row in dist_rows:
        try:
            r_k = int(row['rating'])
            if r_k in rating_dist:
                rating_dist[r_k] = int(row['cnt'] or 0)
        except (KeyError, TypeError, ValueError):
            pass

    total_reviews = sum(rating_dist.values())
    avg_rating = (
        round(sum(k * v for k, v in rating_dist.items()) / total_reviews, 1)
        if total_reviews > 0 else 0.0
    )

    products = _get_active_products_for_reviews(cur)

    return render_template(
        'tienda/resenas.html',
        reviews=reviews,
        total_reviews=total_reviews,
        avg_rating=avg_rating,
        rating_dist=rating_dist,
        products=products,
        rating_filter=rating_filter,
        sku_filter=sku_filter,
    )


@store_bp.route('/resenas/crear', methods=['POST'])
@limiter.limit("10 per hour")
def tienda_resenas_crear():
    customer_id = session.get('customer_id')
    if not customer_id:
        flash('Debes iniciar sesión para publicar tu reseña.', 'error')
        return redirect('/cliente/login?next=/resenas')

    db = get_db()
    cur = db.cursor(dictionary=True)

    next_sku = (request.form.get('next_sku') or '').strip()[:100]
    redirect_url = '/resenas'
    if next_sku:
        cur.execute('SELECT sku FROM products WHERE LOWER(sku) = LOWER(%s) LIMIT 1', [next_sku])
        next_prod = cur.fetchone()
        if next_prod and next_prod.get('sku'):
            redirect_url = f"/producto/{urllib.parse.quote(next_prod['sku'], safe='')}"

    rating_raw = (request.form.get('rating') or '').strip()
    try:
        rating = int(rating_raw)
    except ValueError:
        rating = 0

    comentario = (request.form.get('comentario') or '').strip()
    titulo = (request.form.get('titulo') or '').strip()
    autor_ciudad = (request.form.get('autor_ciudad') or '').strip()
    autor_nombre = (request.form.get('autor_nombre') or session.get('customer_nombre') or '').strip()
    product_sku_raw = (request.form.get('product_sku') or '').strip()[:100]

    if rating < 1 or rating > 5:
        flash('Selecciona una calificación entre 1 y 5 estrellas.', 'error')
        return redirect(redirect_url)
    if len(autor_nombre) < 2 or len(autor_nombre) > 200:
        flash('Ingresa un nombre válido (entre 2 y 200 caracteres).', 'error')
        return redirect(redirect_url)
    if len(comentario) < 10 or len(comentario) > 2000:
        flash('Tu reseña debe tener entre 10 y 2000 caracteres.', 'error')
        return redirect(redirect_url)
    if len(titulo) > 200:
        flash('El título no puede superar los 200 caracteres.', 'error')
        return redirect(redirect_url)
    if len(autor_ciudad) > 120:
        flash('La ciudad no puede superar los 120 caracteres.', 'error')
        return redirect(redirect_url)

    product_sku = None
    product_nombre = None
    if product_sku_raw:
        cur.execute('SELECT sku, nombre FROM products WHERE LOWER(sku) = LOWER(%s) LIMIT 1', [product_sku_raw])
        prod_row = cur.fetchone()
        if prod_row:
            product_sku = prod_row['sku']
            product_nombre = prod_row['nombre']

    cur.execute('''
        SELECT id
        FROM orders
        WHERE customer_id = %s
          AND status != 'cancelado'
          AND (payment_status = 'pagado' OR status IN ('pagado', 'procesando', 'completado'))
        ORDER BY id DESC
        LIMIT 1
    ''', [customer_id])
    paid_order = cur.fetchone()
    is_verified = 1 if paid_order else 0
    order_id = paid_order['id'] if paid_order else None

    cur.execute('''
        INSERT INTO reviews
            (customer_id, invite_id, order_id, product_sku, product_nombre,
             autor_nombre, autor_ciudad, autor_email, rating, titulo, comentario,
             is_verified, is_visible, source)
        VALUES (%s, NULL, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, 'registrado')
    ''', [
        customer_id,
        order_id,
        product_sku,
        product_nombre,
        autor_nombre,
        autor_ciudad or None,
        session.get('customer_email'),
        rating,
        titulo or None,
        comentario,
        is_verified,
    ])
    if hasattr(db, 'commit'):
        db.commit()

    log_event(
        category='cliente',
        action='cliente.review_created',
        details=f'Reseña registrada ({rating}★, sku={product_sku or "general"})',
        severity='success',
        actor_type='cliente',
        actor_id=customer_id,
        actor_name=session.get('customer_email') or autor_nombre,
        target=f'sku:{product_sku}' if product_sku else 'tienda',
    )

    clear_store_cache()
    flash('¡Gracias por compartir tu experiencia! Tu reseña ya está publicada.', 'success')
    return redirect(redirect_url)


@store_bp.route('/resenar/<token>', methods=['GET'])
def tienda_resenar_invitacion_get(token):
    clean_token = (token or '').strip()[:64]
    db = get_db()
    cur = db.cursor(dictionary=True)

    cur.execute('SELECT * FROM review_invites WHERE token = %s LIMIT 1', [clean_token])
    invite = cur.fetchone()
    invite_valid, invalid_reason = _check_review_invite(invite)
    products = _get_active_products_for_reviews(cur) if invite_valid else []

    return render_template(
        'tienda/resenar_invitacion.html',
        invite=invite,
        invite_valid=invite_valid,
        invalid_reason=invalid_reason,
        products=products,
        submitted=False,
        form_data={},
    )


@store_bp.route('/resenar/<token>', methods=['POST'])
@limiter.limit("10 per hour")
def tienda_resenar_invitacion_post(token):
    clean_token = (token or '').strip()[:64]
    db = get_db()
    cur = db.cursor(dictionary=True)

    cur.execute('SELECT * FROM review_invites WHERE token = %s LIMIT 1', [clean_token])
    invite = cur.fetchone()
    invite_valid, invalid_reason = _check_review_invite(invite)
    if not invite_valid:
        return render_template(
            'tienda/resenar_invitacion.html',
            invite=invite,
            invite_valid=False,
            invalid_reason=invalid_reason,
            products=[],
            submitted=False,
            form_data={},
        )

    autor_nombre = (request.form.get('autor_nombre') or '').strip()
    autor_ciudad = (request.form.get('autor_ciudad') or '').strip()
    if 'autor_email' in request.form:
        autor_email = (request.form.get('autor_email') or '').strip()
    else:
        autor_email = (invite.get('email_sugerido') or '').strip()
    titulo = (request.form.get('titulo') or '').strip()
    comentario = (request.form.get('comentario') or '').strip()
    product_sku_raw = (request.form.get('product_sku') or '').strip()[:100]
    rating_raw = (request.form.get('rating') or '').strip()

    try:
        rating = int(rating_raw)
    except ValueError:
        rating = 0

    form_data = {
        'autor_nombre': autor_nombre,
        'autor_ciudad': autor_ciudad,
        'autor_email': autor_email,
        'titulo': titulo,
        'comentario': comentario,
        'product_sku': product_sku_raw,
        'rating': rating,
    }

    error_msg = None
    if len(autor_nombre) < 2 or len(autor_nombre) > 200:
        error_msg = 'Por favor ingresa tu nombre (entre 2 y 200 caracteres).'
    elif rating < 1 or rating > 5:
        error_msg = 'Por favor selecciona una calificación entre 1 y 5 estrellas.'
    elif len(comentario) < 10 or len(comentario) > 2000:
        error_msg = 'Tu comentario debe tener entre 10 y 2000 caracteres.'
    elif len(titulo) > 200:
        error_msg = 'El título no puede superar los 200 caracteres.'
    elif len(autor_ciudad) > 120:
        error_msg = 'La ciudad no puede superar los 120 caracteres.'
    elif len(autor_email) > 200:
        error_msg = 'El correo no puede superar los 200 caracteres.'

    if error_msg:
        flash(error_msg, 'error')
        products = _get_active_products_for_reviews(cur)
        return render_template(
            'tienda/resenar_invitacion.html',
            invite=invite,
            invite_valid=True,
            invalid_reason=None,
            products=products,
            submitted=False,
            form_data=form_data,
        ), 400

    product_sku = None
    product_nombre = None
    if product_sku_raw:
        cur.execute('SELECT sku, nombre FROM products WHERE LOWER(sku) = LOWER(%s) LIMIT 1', [product_sku_raw])
        prod_row = cur.fetchone()
        if prod_row:
            product_sku = prod_row['sku']
            product_nombre = prod_row['nombre']
        elif invite.get('product_sku') and product_sku_raw.lower() == str(invite['product_sku']).lower():
            product_sku = invite['product_sku']
            product_nombre = invite.get('product_nombre')

    max_uses = int(invite.get('max_uses') if invite.get('max_uses') is not None else 1)
    if max_uses > 0:
        cur.execute('''
            UPDATE review_invites
            SET uses_count = uses_count + 1
            WHERE id = %s AND is_active = 1 AND uses_count < max_uses
        ''', [invite['id']])
    else:
        cur.execute('''
            UPDATE review_invites
            SET uses_count = uses_count + 1
            WHERE id = %s AND is_active = 1
        ''', [invite['id']])

    if cur.rowcount == 0:
        if hasattr(db, 'rollback'):
            db.rollback()
        expired_msg = (
            'Este enlace de invitación ya fue utilizado.'
            if max_uses > 0 else
            'Este enlace de invitación se encuentra desactivado.'
        )
        return render_template(
            'tienda/resenar_invitacion.html',
            invite=invite,
            invite_valid=False,
            invalid_reason=expired_msg,
            products=[],
            submitted=False,
            form_data={},
        )

    cur.execute('''
        INSERT INTO reviews
            (customer_id, invite_id, order_id, product_sku, product_nombre,
             autor_nombre, autor_ciudad, autor_email, rating, titulo, comentario,
             is_verified, is_visible, source)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, 1, 'invitacion')
    ''', [
        session.get('customer_id'),
        invite['id'],
        invite.get('order_id'),
        product_sku,
        product_nombre,
        autor_nombre,
        autor_ciudad or None,
        autor_email or None,
        rating,
        titulo or None,
        comentario,
    ])
    if hasattr(db, 'commit'):
        db.commit()

    log_event(
        category='cliente',
        action='cliente.review_created',
        details=f'Reseña por invitación ({rating}★, sku={product_sku or "general"})',
        severity='success',
        actor_type='cliente' if session.get('customer_id') else 'anon',
        actor_id=session.get('customer_id'),
        actor_name=autor_email or autor_nombre,
        target=f'invite:{invite["id"]}',
    )

    clear_store_cache()

    return render_template(
        'tienda/resenar_invitacion.html',
        invite=invite,
        invite_valid=True,
        invalid_reason=None,
        products=[],
        submitted=True,
        submitted_review={
            'autor_nombre': autor_nombre,
            'rating': rating,
            'product_nombre': product_nombre,
        },
        form_data={},
    )


