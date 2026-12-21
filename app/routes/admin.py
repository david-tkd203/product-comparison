import json
import os
import threading
import uuid
from datetime import datetime
from flask import Blueprint, current_app, render_template, request, jsonify, flash, redirect, url_for, make_response, session
from ..db import get_db, rebuild_storefront_cache, set_setting
from ..utils import require_login, _norm_genero, parse_excel, AROMA_FAMILIES, _classify_family, infer_aroma_family
from .. import csrf

admin_bp = Blueprint('admin', __name__)

@admin_bp.route('/admin')
@admin_bp.route('/admin/')
def admin_redirect():
    code = request.args.get('code')
    if code:
        import urllib.request, json
        shop = request.args.get('shop', 'dcw11w-0p.myshopify.com')
        url = f"https://{shop}/admin/oauth/access_token"
        client_id = os.environ.get('SHOPIFY_CLIENT_ID') or 'c7c86c013557a82ada1098651381f1fb'
        client_secret = os.environ.get('SHOPIFY_CLIENT_SECRET', '')
        if not client_secret:
            cur_s = get_db().cursor(dictionary=True)
            cur_s.execute("SELECT setting_value FROM settings WHERE setting_key = 'shopify_client_secret'")
            r_s = cur_s.fetchone()
            client_secret = r_s['setting_value'] if r_s else ''
        payload = json.dumps({
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code
        }).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as resp:
                res_data = json.loads(resp.read().decode())
                token = res_data.get('access_token')
                granted_scope = res_data.get('scope', '')
                if token:
                    db = get_db()
                    set_setting(db, 'shopify_access_token', token)
                    set_setting(db, 'shopify_shop', shop)
                    if granted_scope:
                        set_setting(db, 'shopify_granted_scopes', granted_scope)
                    try:
                        from ..shopify_api import register_shopify_order_webhooks
                        wh_res = register_shopify_order_webhooks(shop=shop, access_token=token, db=db)
                        scope_info = f" Scopes: [{granted_scope}]." if granted_scope else ""
                        if wh_res.get('ok'):
                            flash(f'¡Shopify conectado exitosamente! Token guardado y webhooks de pedidos/reembolsos activos.{scope_info}', 'success')
                        elif wh_res.get('any_ok'):
                            flash(f"¡Shopify conectado! Token guardado y webhooks parcialmente activos.{scope_info} Detalle: {wh_res.get('error', '')}", 'success')
                        else:
                            flash(f"¡Shopify conectado! Token guardado.{scope_info} Aviso webhooks: {wh_res.get('error', 'requiere permiso read_orders')}", 'success')
                    except Exception:
                        flash(f'¡Shopify conectado exitosamente! Token de acceso guardado. Scopes: [{granted_scope}]', 'success')
        except Exception as e:
            flash(f'Error al conectar con Shopify: {e}', 'error')

    if 'user_id' not in session:
        return redirect(url_for('admin.login'))
    return redirect(url_for('admin.admin_productos'))

@admin_bp.route('/admin/productos')
@require_login
def admin_productos():
    query = request.args.get('q', '').strip()
    linea = request.args.get('linea', '').strip()
    genero = request.args.get('genero', '').strip()
    page = max(1, int(request.args.get('page', 1) or 1))
    per_page = 50

    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('SELECT DISTINCT linea FROM products ORDER BY linea')
    lineas = [r['linea'] for r in cur.fetchall()]
    cur.execute('SELECT DISTINCT genero FROM products ORDER BY genero')
    generos = [r['genero'] for r in cur.fetchall()]
    
    # Optimized: Removed JOIN prices
    sql = '''SELECT p.sku, p.nombre, p.linea, p.ean, p.genero, p.formato, p.precio_mayorista AS precio
             FROM products p'''
    params = []
    conditions = []
    if query:
        conditions.append('(p.nombre LIKE %s OR p.sku LIKE %s OR p.linea LIKE %s)')
        like = f'%{query}%'
        params.extend([like, like, like])
    if linea:
        conditions.append('p.linea = %s')
        params.append(linea)
    if genero:
        conditions.append('p.genero = %s')
        params.append(genero)
    if conditions:
        sql += ' WHERE ' + ' AND '.join(conditions)
    sql += ' ORDER BY p.linea, p.nombre'

    cur.execute(f'SELECT COUNT(*) AS cnt FROM ({sql}) AS t', params)
    total = cur.fetchone()['cnt']
    offset = (page - 1) * per_page
    cur.execute(f'{sql} LIMIT %s OFFSET %s', params + [per_page, offset])
    products = cur.fetchall()
    total_pages = (total + per_page - 1) // per_page if total else 1
    
    cur.execute('SELECT MAX(import_date) as d FROM imports')
    latest_row = cur.fetchone()
    latest = latest_row['d'] if latest_row else None
    
    db.close()
    return render_template('admin_productos.html', products=products, query=query,
                          linea=linea, genero=genero, lineas=lineas,
                          generos=generos, latest=latest, total=total,
                          page=page, per_page=per_page, total_pages=total_pages)

@admin_bp.route('/upload', methods=['GET', 'POST'])
@require_login
def upload():
    today_str = datetime.today().strftime('%Y-%m-%d')
    if request.method == 'POST':
        file = request.files.get('file')
        import_date_str = request.form.get('import_date', '').strip()
        if not file or not file.filename or not file.filename.lower().endswith('.xlsx'):
            flash('Subí un archivo .xlsx válido', 'error')
            return render_template('upload.html', today_date=today_str)
        if import_date_str:
            try:
                import_date = datetime.strptime(import_date_str, '%Y-%m-%d').date()
            except ValueError:
                flash('Fecha inválida. Usá YYYY-MM-DD', 'error')
                return render_template('upload.html', today_date=today_str)
        else:
            import_date = datetime.today().date()

        os.makedirs('uploads', exist_ok=True)
        unique_name = f"upload_{uuid.uuid4().hex}_{file.filename}"
        filepath = os.path.join('uploads', unique_name)
        
        try:
            file.save(filepath)
            data = parse_excel(filepath)
        except Exception as e:
            if os.path.exists(filepath):
                try: os.remove(filepath)
                except Exception: pass
            flash(f'Error al leer el Excel: {e}', 'error')
            return render_template('upload.html', today_date=today_str)

        mark_missing_vals = request.form.getlist('mark_missing_unavailable')
        mark_missing_unavailable = ('1' in mark_missing_vals) if mark_missing_vals else True

        db = get_db()
        cur = db.cursor(dictionary=True)
        try:
            # Si ya existe la importación con esa fecha, actualizamos en lugar de abortar
            cur.execute('SELECT id FROM imports WHERE import_date = %s', [import_date])
            existing_import = cur.fetchone()

            count = 0
            uploaded_skus_lower = set()
            for _, row in data.iterrows():
                sku_val = str(row['sku']).strip()[:50]
                if not sku_val or sku_val.lower() == 'nan':
                    continue
                uploaded_skus_lower.add(sku_val.lower())

                nombre_val = str(row['nombre']).strip()
                linea_val = str(row.get('linea', '')).strip()[:100]
                aroma, _aroma_src = infer_aroma_family(nombre=nombre_val, linea=linea_val)
                ean_val = str(row.get('ean', '')).strip()[:50]
                if ean_val.lower() == 'nan': ean_val = ''
                genero_val = str(_norm_genero(row.get('genero', ''))).strip()[:50]
                formato_val = str(row.get('formato', '')).strip()[:50]
                if formato_val.lower() == 'nan': formato_val = ''
                precio_val = int(row.get('precio', 0) or 0)

                cur.execute('''INSERT INTO products (sku, nombre, linea, ean, genero, formato, aroma_family)
                               VALUES (%s, %s, %s, %s, %s, %s, %s)
                               ON DUPLICATE KEY UPDATE nombre=VALUES(nombre), linea=VALUES(linea),
                               ean=COALESCE(NULLIF(VALUES(ean), ''), ean), genero=VALUES(genero), formato=VALUES(formato),
                               aroma_family=COALESCE(NULLIF(TRIM(aroma_family), ''), VALUES(aroma_family))''',
                       [sku_val, nombre_val, linea_val, ean_val,
                        genero_val, formato_val, aroma])
                cur.execute('INSERT INTO prices (sku, import_date, precio) VALUES (%s, %s, %s) ON DUPLICATE KEY UPDATE precio = VALUES(precio)',
                       [sku_val, import_date, precio_val])
                count += 1
                if count % 500 == 0:
                    db.commit()

            deactivated_count = 0
            shopify_ids_to_draft = []
            if mark_missing_unavailable and len(uploaded_skus_lower) > 0:
                cur.execute(
                    'SELECT sku, nombre, shopify_product_id '
                    'FROM products WHERE is_active = 1 OR COALESCE(stock, 0) > 0'
                )
                current_available = cur.fetchall() or []
                missing_rows = [
                    r for r in current_available
                    if str(r.get('sku') or '').strip().lower() not in uploaded_skus_lower
                ]
                if missing_rows:
                    missing_skus = [r['sku'] for r in missing_rows]
                    for i in range(0, len(missing_skus), 500):
                        chunk = missing_skus[i:i + 500]
                        ph = ', '.join(['%s'] * len(chunk))
                        cur.execute(
                            f'UPDATE products SET is_active = 0, stock = 0 WHERE sku IN ({ph})',
                            chunk
                        )
                    deactivated_count = len(missing_rows)
                    shopify_ids_to_draft = [
                        str(r['shopify_product_id']).strip()
                        for r in missing_rows
                        if r.get('shopify_product_id') and str(r['shopify_product_id']).strip()
                    ]

            deact_msg = (
                f' Se marcaron {deactivated_count} perfume(s) como no disponibles por no figurar en el Excel.'
                if deactivated_count > 0 else ''
            )
            if existing_import:
                cur.execute('UPDATE imports SET filename = %s, product_count = %s WHERE id = %s',
                            [file.filename, count, existing_import['id']])
                flash(f'Actualizada lista con fecha {import_date}: {count} productos procesados.{deact_msg}', 'success')
            else:
                cur.execute('INSERT INTO imports (filename, import_date, product_count) VALUES (%s, %s, %s)',
                            [file.filename, import_date, count])
                flash(f'Importados exitosamente {count} productos con fecha {import_date}.{deact_msg}', 'success')
            
            db.commit()
            
            # Materializar caché de precios y tienda de forma segura
            try:
                rebuild_storefront_cache(db)
            except Exception as cache_err:
                print(f"Warning: rebuild_storefront_cache failed: {cache_err}")

            try:
                from .store import clear_store_cache
                clear_store_cache()
            except Exception as store_cache_err:
                print(f"Warning: clear_store_cache failed: {store_cache_err}")

            try:
                from ..audit import log_event
                log_event(
                    category='admin',
                    severity='info',
                    action='admin.upload_excel',
                    target=f'import:{import_date}',
                    details=f'Archivo {file.filename}: {count} importados, {deactivated_count} marcados como no disponibles',
                )
            except Exception as audit_err:
                print(f"Warning: audit log_event failed on upload: {audit_err}")

            if shopify_ids_to_draft:
                try:
                    app_obj = current_app._get_current_object()

                    def _draft_missing_shopify_async(flask_app, prod_ids):
                        try:
                            with flask_app.app_context():
                                from ..shopify_api import deactivate_shopify_products
                                bg_db = None
                                try:
                                    bg_db = get_db()
                                except Exception:
                                    bg_db = None
                                deactivate_shopify_products(prod_ids, db=bg_db)
                        except Exception as sh_err:
                            print(f"Warning: deactivate_shopify_products failed: {sh_err}")

                    t = threading.Thread(
                        target=_draft_missing_shopify_async,
                        args=(app_obj, list(shopify_ids_to_draft)),
                        daemon=True,
                    )
                    t.start()
                except Exception as thread_err:
                    print(f"Warning: failed spawning Shopify draft thread: {thread_err}")

        except Exception as e:
            db.rollback()
            flash(f'Error al guardar en base de datos: {e}', 'error')
        finally:
            try:
                cur.close()
            except Exception:
                pass
            try:
                db.close()
            except Exception:
                pass
            if os.path.exists(filepath):
                try: os.remove(filepath)
                except Exception: pass
        return redirect(url_for('admin.admin_productos'))
    return render_template('upload.html', today_date=today_str)


@admin_bp.route('/upload/preview', methods=['POST'])
@require_login
def upload_preview():
    file = request.files.get('file')
    if not file or not file.filename or not file.filename.lower().endswith('.xlsx'):
        return jsonify({'ok': False, 'error': 'Por favor sube un archivo con extensión .xlsx'}), 400

    os.makedirs('uploads', exist_ok=True)
    temp_filename = f"preview_{uuid.uuid4().hex}.xlsx"
    filepath = os.path.join('uploads', temp_filename)

    try:
        file.save(filepath)
        data = parse_excel(filepath)

        # Convertir a tipos nativos para serialización JSON segura (evitar TypeError de numpy/NaN)
        sample = []
        for _, r in data.head(20).iterrows():
            ean_str = str(r.get('ean', '') or '').strip()
            if ean_str.lower() == 'nan': ean_str = ''
            linea_str = str(r.get('linea', '') or '').strip()
            if linea_str.lower() == 'nan': linea_str = ''
            formato_str = str(r.get('formato', '') or '').strip()
            if formato_str.lower() == 'nan': formato_str = ''

            sample.append({
                'sku': str(r.get('sku', '') or '').strip()[:50],
                'ean': ean_str[:50],
                'linea': linea_str[:100],
                'nombre': str(r.get('nombre', '') or '').strip(),
                'genero': str(r.get('genero', '') or '').strip()[:50],
                'formato': formato_str[:50],
                'precio': int(r.get('precio', 0) or 0)
            })

        total_rows = int(len(data))

        uploaded_skus_lower = {
            str(s).strip()[:50].lower()
            for s in data['sku']
            if str(s or '').strip() and str(s or '').strip().lower() != 'nan'
        }
        will_deactivate_count = 0
        will_deactivate_sample = []
        if uploaded_skus_lower:
            db = None
            cur = None
            try:
                db = get_db()
                cur = db.cursor(dictionary=True)
                cur.execute(
                    'SELECT sku, nombre, linea, stock, is_active '
                    'FROM products WHERE is_active = 1 OR COALESCE(stock, 0) > 0'
                )
                active_rows = cur.fetchall() or []
                missing_active = [
                    r for r in active_rows
                    if str(r.get('sku') or '').strip().lower() not in uploaded_skus_lower
                ]
                will_deactivate_count = len(missing_active)
                will_deactivate_sample = [
                    {
                        'sku': r['sku'],
                        'nombre': r['nombre'],
                        'linea': r.get('linea') or ''
                    }
                    for r in missing_active[:15]
                ]
            except Exception:
                will_deactivate_count = 0
                will_deactivate_sample = []
            finally:
                if cur is not None:
                    try:
                        cur.close()
                    except Exception:
                        pass
                if db is not None:
                    try:
                        db.close()
                    except Exception:
                        pass

        return jsonify({
            'ok': True,
            'total_rows': total_rows,
            'sample': sample,
            'will_deactivate_count': will_deactivate_count,
            'will_deactivate_sample': will_deactivate_sample,
        })
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 400
    finally:
        if os.path.exists(filepath):
            try:
                os.remove(filepath)
            except Exception:
                pass


@admin_bp.route('/compare')
@require_login
def compare():
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('SELECT import_date, filename, product_count FROM imports ORDER BY import_date DESC')
    raw_imports = cur.fetchall()

    imports = []
    for imp in raw_imports:
        d_str = str(imp['import_date'])
        imports.append({
            'import_date': d_str,
            'filename': imp.get('filename') or '',
            'product_count': imp.get('product_count') or 0
        })

    a_date = request.args.get('a', '').strip()
    b_date = request.args.get('b', '').strip()
    query = request.args.get('q', '').strip()
    filtro_estado = request.args.get('estado', '').strip()

    # Si no se indicaron fechas, auto-seleccionar la más reciente (b) y la anterior (a)
    if not b_date and imports:
        b_date = imports[0]['import_date']
    if not a_date and len(imports) >= 2:
        a_date = imports[1]['import_date']
    elif not a_date and imports:
        a_date = imports[0]['import_date']

    diffs = []
    summary = None

    if a_date and b_date:
        # Full Outer Union para capturar subidas, bajadas, iguales, nuevos y de baja
        sql = '''
            SELECT 
                p.sku, 
                p.nombre, 
                p.linea, 
                p.genero, 
                p.formato,
                p.precio_venta,
                pa.precio AS precio_a,
                pb.precio AS precio_b,
                (COALESCE(pb.precio, 0) - COALESCE(pa.precio, 0)) AS diff,
                CASE 
                    WHEN pa.precio IS NOT NULL AND pa.precio > 0 AND pb.precio IS NOT NULL 
                    THEN ROUND((pb.precio - pa.precio) * 100.0 / pa.precio, 1)
                    ELSE NULL
                END AS pct,
                CASE 
                    WHEN pa.precio IS NULL THEN 'nuevo'
                    WHEN pb.precio IS NULL THEN 'baja'
                    WHEN pb.precio > pa.precio THEN 'subio'
                    WHEN pb.precio < pa.precio THEN 'bajo'
                    ELSE 'igual'
                END AS estado
            FROM (
                SELECT sku FROM prices WHERE import_date = %s
                UNION
                SELECT sku FROM prices WHERE import_date = %s
            ) union_skus
            JOIN products p ON p.sku = union_skus.sku
            LEFT JOIN prices pa ON pa.sku = union_skus.sku AND pa.import_date = %s
            LEFT JOIN prices pb ON pb.sku = union_skus.sku AND pb.import_date = %s
        '''
        params = [a_date, b_date, a_date, b_date]

        if query:
            sql += ' WHERE (p.nombre LIKE %s OR p.sku LIKE %s OR p.linea LIKE %s)'
            like = f'%{query}%'
            params.extend([like, like, like])

        sql += '''
            ORDER BY 
                CASE 
                    WHEN pa.precio IS NULL THEN 1
                    WHEN pb.precio > pa.precio THEN 2
                    WHEN pb.precio < pa.precio THEN 3
                    WHEN pb.precio IS NULL THEN 5
                    ELSE 4
                END,
                ABS(COALESCE(pb.precio, 0) - COALESCE(pa.precio, 0)) DESC,
                p.nombre ASC
        '''

        cur.execute(sql, params)
        all_diffs = cur.fetchall()

        # Calcular métricas de resumen
        subieron = sum(1 for d in all_diffs if d['estado'] == 'subio')
        bajaron = sum(1 for d in all_diffs if d['estado'] == 'bajo')
        iguales = sum(1 for d in all_diffs if d['estado'] == 'igual')
        nuevos = sum(1 for d in all_diffs if d['estado'] == 'nuevo')
        bajas = sum(1 for d in all_diffs if d['estado'] == 'baja')

        summary = {
            'a_date': a_date,
            'b_date': b_date,
            'total': len(all_diffs),
            'subieron': subieron,
            'bajaron': bajaron,
            'iguales': iguales,
            'nuevos': nuevos,
            'bajas': bajas
        }

        # Filtrar por tab de estado seleccionado
        if filtro_estado:
            if filtro_estado == 'subieron':
                diffs = [d for d in all_diffs if d['estado'] == 'subio']
            elif filtro_estado == 'bajaron':
                diffs = [d for d in all_diffs if d['estado'] == 'bajo']
            elif filtro_estado == 'nuevos':
                diffs = [d for d in all_diffs if d['estado'] == 'nuevo']
            elif filtro_estado == 'bajas':
                diffs = [d for d in all_diffs if d['estado'] == 'baja']
            elif filtro_estado == 'iguales':
                diffs = [d for d in all_diffs if d['estado'] == 'igual']
            else:
                diffs = all_diffs
        else:
            diffs = all_diffs

    db.close()
    return render_template('compare.html', imports=imports, a=a_date, b=b_date,
                           diffs=diffs, summary=summary, query=query, estado=filtro_estado)

@admin_bp.route('/admin/inventario')
@require_login
def admin_inventario():
    query = request.args.get('q', '').strip()
    tab = request.args.get('tab', 'todos').strip().lower()
    if tab not in ('todos', 'disponibles', 'no_disponibles', 'sin_familia'):
        tab = 'todos'
    try:
        page = max(1, int(request.args.get('page', 1) or 1))
    except (TypeError, ValueError):
        page = 1
    per_page = 50

    db = get_db()
    cur = None
    try:
        from ..db import _get_margen, _get_costo_envio, _get_incluir_envio
        margen = _get_margen(db)
        costo_envio = _get_costo_envio(db)
        incluir_envio = _get_incluir_envio(db)
        cur = db.cursor(dictionary=True)

        # Optimized: Removed JOIN prices
        sql = '''SELECT p.sku, p.ean, p.nombre, p.linea, p.genero, p.stock, p.is_active, p.aroma_family,
                        p.precio_mayorista AS precio_mayor,
                        p.precio_venta
                 FROM products p
                 WHERE 1=1'''
        params = []
        if tab == 'disponibles':
            sql += ' AND p.is_active = 1 AND COALESCE(p.stock, 0) > 0'
        elif tab == 'no_disponibles':
            sql += ' AND (COALESCE(p.is_active, 0) = 0 OR COALESCE(p.stock, 0) <= 0)'
        elif tab == 'sin_familia':
            sql += " AND (p.aroma_family IS NULL OR TRIM(p.aroma_family) = '')"

        if query:
            sql += ' AND (p.nombre LIKE %s OR p.sku LIKE %s OR p.linea LIKE %s OR (p.ean IS NOT NULL AND p.ean LIKE %s))'
            like = f'%{query}%'
            params.extend([like, like, like, like])
        sql += ' ORDER BY p.linea, p.nombre'

        cur.execute(f'SELECT COUNT(*) AS cnt FROM ({sql}) AS t', params)
        total = cur.fetchone()['cnt']
        total_pages = (total + per_page - 1) // per_page if total else 1
        page = min(page, total_pages)
        offset = (page - 1) * per_page
        cur.execute(f'{sql} LIMIT %s OFFSET %s', params + [per_page, offset])
        products = cur.fetchall()
        for p in products:
            p['genero_norm'] = _norm_genero(p.get('genero'))

        cur.execute('''
            SELECT
                COUNT(*) AS c_todos,
                SUM(CASE WHEN is_active = 1 AND COALESCE(stock, 0) > 0 THEN 1 ELSE 0 END) AS c_disponibles,
                SUM(CASE WHEN COALESCE(is_active, 0) = 0 OR COALESCE(stock, 0) <= 0 THEN 1 ELSE 0 END) AS c_no_disponibles,
                SUM(CASE WHEN aroma_family IS NULL OR TRIM(aroma_family) = '' THEN 1 ELSE 0 END) AS c_sin_familia
            FROM products
        ''')
        counts_row = cur.fetchone() or {}
        total_catalogo = int(counts_row.get('c_todos') or 0)
        activos = int(counts_row.get('c_disponibles') or 0)
        no_disponibles = int(counts_row.get('c_no_disponibles') or 0)
        sin_familia = int(counts_row.get('c_sin_familia') or 0)
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        db.close()

    return render_template('inventario.html', products=products, query=query, tab=tab,
                           total=total, total_catalogo=total_catalogo,
                           page=page, per_page=per_page, total_pages=total_pages,
                           margen_tienda=margen, costo_envio=costo_envio, incluir_envio=incluir_envio,
                           activos=activos, no_disponibles=no_disponibles, sin_familia=sin_familia,
                           familias=sorted(AROMA_FAMILIES.keys()))


@admin_bp.route('/admin/inventario/obtener-familias', methods=['POST'])
@require_login
def admin_obtener_familias():
    from ..olfactory import backfill_missing_aroma_families
    db = get_db()
    try:
        stats = backfill_missing_aroma_families(db, online_lookup=True, online_limit=60)
    finally:
        db.close()

    try:
        from .store import clear_store_cache
        clear_store_cache()
    except Exception:
        pass

    by_src = stats.get('by_source') or {}
    updated = stats.get('updated', 0)
    remaining = stats.get('remaining', 0)
    checked = stats.get('checked', 0)

    try:
        from ..audit import log_event
        log_event(
            category='admin',
            action='inventario.aroma_families_backfill',
            details=f"Familias obtenidas: {updated}/{checked} (restantes={remaining}, fuentes={by_src})",
            severity='info',
            actor_type='admin',
            actor_id=session.get('user_id'),
            actor_name=session.get('username'),
            target='products:aroma_family',
        )
    except Exception:
        pass

    if checked == 0:
        flash('Todos los perfumes ya tienen familia olfativa asignada.', 'success')
        return redirect(url_for('admin.admin_inventario'))

    parts = []
    n_notes = (by_src.get('aromas', 0) + by_src.get('body_html', 0))
    if n_notes:
        parts.append(f'{n_notes} desde notas/descripciones')
    if by_src.get('signature', 0):
        parts.append(f"{by_src['signature']} desde catálogo olfativo")
    if by_src.get('name_keywords', 0):
        parts.append(f"{by_src['name_keywords']} desde nombre")
    if by_src.get('online', 0):
        parts.append(f"{by_src['online']} desde búsqueda online")
    breakdown = f" ({', '.join(parts)})" if parts else ''

    if updated > 0:
        msg = f"Se obtuvo la familia olfativa de {updated} perfumes{breakdown}."
        if remaining > 0:
            msg += f" Quedan {remaining} sin identificar (podés revisarlos en la pestaña 'Sin familia')."
        flash(msg, 'success')
    else:
        flash(f"No se pudieron identificar automáticamente los {remaining} perfumes restantes. Podés asignar su familia manualmente abajo.", 'error')

    return redirect(url_for('admin.admin_inventario', tab='sin_familia' if remaining > 0 else 'todos'))

@admin_bp.route('/admin/activar-todo')
@require_login
def admin_activar_todo():
    db = get_db()
    try:
        cur = db.cursor()
        cur.execute("UPDATE products SET is_active = 1, stock = CASE WHEN stock <= 0 THEN 5 ELSE stock END WHERE precio_venta > 0")
        db.commit()
        rebuild_storefront_cache(db)
    finally:
        db.close()
    try:
        from .store import clear_store_cache
        clear_store_cache()
    except Exception:
        pass
    flash('Todo el catálogo con precio ha sido activado y publicado.', 'success')
    return redirect(url_for('admin.admin_inventario'))

@admin_bp.route('/api/update_inventory', methods=['POST'])
@require_login
def update_inventory():
    data = request.get_json()
    sku = data.get('sku')
    stock = data.get('stock')
    is_active = data.get('is_active')
    aroma_family = data.get('aroma_family')

    db = get_db()
    cur = db.cursor()
    try:
        cur.execute('UPDATE products SET stock=%s, is_active=%s, aroma_family=%s WHERE sku=%s',
               [stock, 1 if is_active else 0, aroma_family, sku])
        db.commit()
        try:
            from .store import clear_store_cache
            clear_store_cache()
        except Exception:
            pass
        return jsonify({'ok': True})
    except Exception as e:
        db.rollback()
        return jsonify({'ok': False, 'error': str(e)})
    finally:
        cur.close()
        db.close()

@admin_bp.route('/admin/config', methods=['POST'])
@require_login
def admin_config():
    db = get_db()
    from ..db import _get_costo_envio, _get_incluir_envio, set_setting, rebuild_storefront_cache
    from ..shopify_api import sync_free_shipping_to_shopify, sync_prices_to_shopify_variants

    margen = request.form.get('margen_tienda', '').strip().replace(',', '.')
    costo_envio_raw = request.form.get('costo_envio', '').strip().replace('$', '').replace('.', '').replace(',', '')
    action = request.form.get('action', 'save')

    if margen:
        try:
            m = float(margen)
            if not (0 <= m <= 500):
                raise ValueError()
            set_setting(db, 'margen_pct', int(m) if m == int(m) else m)
        except ValueError:
            flash('El margen debe ser un número entre 0 y 500', 'error')
            db.close()
            return redirect(url_for('admin.admin_inventario'))

    if costo_envio_raw:
        try:
            c = int(costo_envio_raw)
            if c < 0:
                raise ValueError()
            set_setting(db, 'costo_envio', c)
        except ValueError:
            flash('El costo de envío debe ser un número entero mayor o igual a 0', 'error')
            db.close()
            return redirect(url_for('admin.admin_inventario'))

    current_envio_active = _get_incluir_envio(db)

    try:
        if action == 'toggle_envio':
            # Alternar la suma de costo de envío
            new_state = not current_envio_active
            set_setting(db, 'incluir_envio_en_precio', '1' if new_state else '0')
            rebuild_storefront_cache(db)
            costo_actual = _get_costo_envio(db)

            # Consumo de la API de Shopify
            ok_sh, msg_sh = sync_free_shipping_to_shopify(enable=new_state, db=db)
            updated_vars, _, _ = sync_prices_to_shopify_variants(db=db, limit=150)

            if new_state:
                flash(f'¡Envío Gratis activado! Se sumaron ${costo_actual:,} CLP al precio de los productos. Shopify: {msg_sh} ({updated_vars} variantes sincronizadas)', 'success')
            else:
                flash(f'Envío Gratis desactivado. Precios recalculados con margen base. Shopify: {msg_sh} ({updated_vars} variantes actualizadas)', 'info')

        elif action == 'sync_shopify':
            # Sincronización explícita de precios y regla de envío gratis a Shopify
            rebuild_storefront_cache(db)
            ok_sh, msg_sh = sync_free_shipping_to_shopify(enable=current_envio_active, db=db)
            updated_vars, err_vars, _ = sync_prices_to_shopify_variants(db=db, limit=200)
            flash(f'Precios y Regla de Envío sincronizados con Shopify: {msg_sh} ({updated_vars} variantes actualizadas, {err_vars} con error u omitidas).', 'success')

        else:
            # Guardar normal
            rebuild_storefront_cache(db)
            flash('Ajustes de margen y costo de envío guardados correctamente.', 'success')
    except Exception as e:
        import logging
        logging.getLogger(__name__).exception("Error en /admin/config")
        flash(f'Error al aplicar configuración ({type(e).__name__}): {e}', 'error')
    finally:
        try:
            db.close()
        except Exception:
            pass

    return redirect(url_for('admin.admin_inventario'))

def _parse_json_list(raw_val):
    if not raw_val:
        return []
    if isinstance(raw_val, list):
        return raw_val
    try:
        parsed = json.loads(raw_val)
        return parsed if isinstance(parsed, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


@admin_bp.route('/pedidos')
@require_login
def pedidos():
    db = get_db()
    cur = db.cursor(dictionary=True)
    status_filter = request.args.get('status', '').strip().lower()
    channel_filter = request.args.get('channel', 'confirmados').strip().lower()
    if channel_filter not in ('confirmados', 'shopify', 'whatsapp', 'whatsapp_pendiente', 'all'):
        channel_filter = 'confirmados'

    shopify_sql = "(COALESCE(o.payment_method, '') = 'shopify' OR COALESCE(o.link_token, '') LIKE 'SHOPIFY-%')"
    paid_sql = "(COALESCE(o.payment_status, '') = 'pagado' OR COALESCE(o.status, '') IN ('pagado', 'procesando', 'completado'))"
    confirmed_sql = f"({shopify_sql} OR {paid_sql})"
    whatsapp_all_sql = f"(NOT {shopify_sql})"
    whatsapp_unpaid_sql = f"(NOT {shopify_sql} AND NOT {paid_sql} AND COALESCE(o.status, '') != 'cancelado')"

    channel_conditions = []
    if channel_filter == 'confirmados':
        channel_conditions.append(confirmed_sql)
    elif channel_filter == 'shopify':
        channel_conditions.append(shopify_sql)
    elif channel_filter == 'whatsapp':
        channel_conditions.append(whatsapp_all_sql)
    elif channel_filter == 'whatsapp_pendiente':
        channel_conditions.append(whatsapp_unpaid_sql)

    sql = 'SELECT * FROM orders o'
    conditions = list(channel_conditions)
    params = []
    if status_filter in ('nuevo', 'pagado', 'procesando', 'completado', 'cancelado'):
        conditions.append('o.status = %s')
        params.append(status_filter)
    else:
        status_filter = ''

    if conditions:
        sql += ' WHERE ' + ' AND '.join(conditions)
    sql += ' ORDER BY o.created_at DESC LIMIT 200'
    cur.execute(sql, params)
    orders_list = cur.fetchall()

    for o in orders_list:
        try:
            o['items'] = json.loads(o['items_json']) if o.get('items_json') else []
        except (json.JSONDecodeError, TypeError):
            o['items'] = []
        o['shopify_transactions'] = _parse_json_list(o.get('shopify_transactions_json'))
        o['shopify_events'] = _parse_json_list(o.get('shopify_events_json'))
        is_shopify = (
            o.get('payment_method') == 'shopify'
            or str(o.get('link_token') or '').startswith('SHOPIFY-')
        )
        is_paid = (
            o.get('payment_status') == 'pagado'
            or (o.get('status') in ('pagado', 'procesando', 'completado') and o.get('payment_status') != 'reembolsado')
        )
        o['is_shopify'] = is_shopify
        o['is_paid'] = is_paid
        shopify_num = str(o.get('shopify_order_number') or '').strip()
        o['channel_label'] = f"Shopify {shopify_num}".strip() if is_shopify else 'WhatsApp'

    count_sql = 'SELECT o.status, COUNT(*) as cnt FROM orders o'
    if channel_conditions:
        count_sql += ' WHERE ' + ' AND '.join(channel_conditions)
    count_sql += ' GROUP BY o.status'
    cur.execute(count_sql)
    counts = cur.fetchall() or []
    status_counts = {
        'all': 0,
        'nuevo': 0,
        'pagado': 0,
        'procesando': 0,
        'completado': 0,
        'cancelado': 0,
    }
    for row in counts:
        st = str(row.get('status') or '').strip().lower()
        cnt = int(row.get('cnt') or 0)
        status_counts['all'] += cnt
        if st in status_counts:
            status_counts[st] = cnt

    cur.execute(f"SELECT COUNT(*) AS cnt FROM orders o WHERE {whatsapp_unpaid_sql}")
    pending_wa_row = cur.fetchone() or {}
    pending_whatsapp_count = int(pending_wa_row.get('cnt') or 0)

    db.close()
    return render_template(
        'pedidos.html',
        orders=orders_list,
        counts=counts,
        status_counts=status_counts,
        status_filter=status_filter,
        channel_filter=channel_filter,
        pending_whatsapp_count=pending_whatsapp_count,
    )

@admin_bp.route('/pedidos/<int:order_id>/status', methods=['POST'])
@require_login
def update_pedido_status(order_id):
    status = (request.form.get('status') or '').strip().lower()
    if status not in ['nuevo', 'pagado', 'procesando', 'completado', 'cancelado']:
        flash('Estado inválido', 'error')
        return redirect(url_for('admin.pedidos'))
    
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('SELECT * FROM orders WHERE id = %s', [order_id])
    order = cur.fetchone()
    if not order:
        db.close()
        flash(f'Pedido #{order_id} no encontrado', 'error')
        return redirect(url_for('admin.pedidos'))

    was_paid = (
        order.get('payment_status') == 'pagado'
        or order.get('status') in ('pagado', 'procesando', 'completado')
    )
    was_cancelled = (
        order.get('status') == 'cancelado'
        or order.get('payment_status') == 'cancelado'
    )

    puntos_acreditados = int(order.get('puntos_ganados') or 0)

    def _redecrement_stock_on_reactivate():
        """Re-decrements stock symmetrically when reactivating a cancelled order.
        Returns (True, None) on success or (False, error_message) if stock is insufficient."""
        if not (was_cancelled and order.get('items_json')):
            return True, None
        try:
            items_re = json.loads(order['items_json'])
            if not isinstance(items_re, list):
                return True, None
            sku_totals = {}
            for it in items_re:
                it_sku = str(it.get('sku') or '').strip()
                it_qty = int(it.get('qty') or 1)
                if it_sku and not it_sku.startswith('REW-') and it_qty > 0:
                    sku_totals[it_sku] = sku_totals.get(it_sku, 0) + it_qty

            decremented = []
            for it_sku, it_qty in sku_totals.items():
                cur.execute(
                    '''UPDATE products
                       SET stock = stock - %s,
                           sales_count = COALESCE(sales_count, 0) + %s,
                           popularity_score = COALESCE(popularity_score, 0) + (%s * 20)
                       WHERE sku = %s AND COALESCE(stock, 0) >= %s''',
                    [it_qty, it_qty, it_qty, it_sku, it_qty]
                )
                if cur.rowcount == 0:
                    # Revert any prior decrements in this reactivation
                    for prev_sku, prev_qty in decremented:
                        cur.execute(
                            '''UPDATE products
                               SET stock = COALESCE(stock, 0) + %s,
                                   sales_count = GREATEST(0, COALESCE(sales_count, 0) - %s),
                                   popularity_score = GREATEST(0, COALESCE(popularity_score, 0) - (%s * 20))
                               WHERE sku = %s''',
                            [prev_qty, prev_qty, prev_qty, prev_sku]
                        )
                    return False, f'Stock insuficiente para reactivar el pedido #{order_id} (SKU {it_sku} requiere {it_qty} u.).'
                decremented.append((it_sku, it_qty))
            return True, None
        except Exception as e:
            print(f"[ADMIN ERROR] Error al descontar stock al reactivar pedido #{order_id}: {e}")
            return False, f'Error al verificar stock para reactivar el pedido #{order_id}.'

    if status in ('pagado', 'procesando', 'completado'):
        current_stage = (order.get('dispatch_stage') or '').strip().lower()
        new_stage = 'recibido' if current_stage in ('', 'pendiente_pago', 'cancelado') else current_stage

        ok_stock, stock_err = _redecrement_stock_on_reactivate()
        if not ok_stock:
            db.close()
            flash(stock_err, 'error')
            return redirect(url_for('admin.pedidos'))

        if not was_paid and order.get('customer_id') and puntos_acreditados == 0:
            total_val = int(order.get('total') or 0)
            pts = int(total_val // 100) if total_val > 0 else 0
            if pts > 0:
                puntos_acreditados = pts
                cur.execute('UPDATE customers SET puntos = puntos + %s WHERE id = %s', [pts, order['customer_id']])
                cur.execute(
                    '''INSERT INTO customer_points_history (customer_id, puntos, motivo, order_id)
                       VALUES (%s, %s, %s, %s)''',
                    [order['customer_id'], pts, 'Pago confirmado de pedido', order_id]
                )

        cur.execute(
            '''UPDATE orders
               SET status = %s,
                   payment_status = 'pagado',
                   dispatch_stage = %s,
                   puntos_ganados = %s
               WHERE id = %s''',
            [status, new_stage, puntos_acreditados, order_id]
        )
        db.commit()

        # Enviar correo de confirmación con Boleta PDF solo al transicionar de no-pagado a pagado
        if not was_paid:
            customer_email = order.get('email')
            if not customer_email and order.get('customer_id'):
                cur.execute("SELECT email FROM customers WHERE id = %s", [order['customer_id']])
                c_row = cur.fetchone()
                if c_row:
                    customer_email = c_row.get('email')

            if customer_email:
                try:
                    items = json.loads(order['items_json']) if order.get('items_json') else []
                    is_shopify = (
                        order.get('payment_method') == 'shopify'
                        or str(order.get('link_token') or '').startswith('SHOPIFY-')
                    )
                    shopify_num = order.get('shopify_order_number') or ''
                    pay_gw = (order.get('payment_gateway') or '').strip()
                    from ..mailer import send_order_confirmation_email
                    order_data = {
                        'id': order['id'],
                        'nombre': order.get('nombre'),
                        'telefono': order.get('telefono'),
                        'email': customer_email,
                        'items': items,
                        'total': order.get('total', 0),
                        'descuento': order.get('descuento', 0),
                        'cupon_codigo': order.get('cupon_codigo'),
                        'puntos_ganados': puntos_acreditados,
                        'status': status,
                        'payment_status': 'pagado',
                        'payment_method': order.get('payment_method') or ('shopify' if is_shopify else 'whatsapp'),
                        'shopify_order_number': shopify_num,
                        'shopify_confirmation_number': order.get('shopify_confirmation_number') or '',
                        'shopify_payment_id': order.get('shopify_payment_id') or '',
                        'payment_gateway': pay_gw,
                        'metodo_pago': (pay_gw or (f"Shopify Online ({shopify_num})" if shopify_num else 'Shopify Online')) if is_shopify else 'WhatsApp / Transferencia',
                        'fecha': order['created_at'].strftime("%d/%m/%Y %H:%M") if order.get('created_at') else None
                    }
                    send_order_confirmation_email(customer_email, order_data, attach_boleta=True)
                except Exception as e:
                    print(f"[ADMIN ERROR] Error al enviar confirmación con boleta: {e}")

    elif status == 'cancelado':
        cur.execute(
            '''UPDATE orders
               SET status = 'cancelado',
                   payment_status = 'cancelado',
                   dispatch_stage = 'cancelado'
               WHERE id = %s''',
            [order_id]
        )

        # Restaurar stock simétricamente al cancelar cualquier pedido activo (no cancelado previamente)
        if not was_cancelled and order.get('items_json'):
            try:
                items = json.loads(order['items_json'])
                if isinstance(items, list):
                    for it in items:
                        it_sku = str(it.get('sku') or '').strip()
                        it_qty = int(it.get('qty') or 1)
                        if it_sku and not it_sku.startswith('REW-') and it_qty > 0:
                            cur.execute(
                                '''UPDATE products
                                   SET stock = COALESCE(stock, 0) + %s,
                                       sales_count = GREATEST(0, COALESCE(sales_count, 0) - %s),
                                       popularity_score = GREATEST(0, COALESCE(popularity_score, 0) - (%s * 20))
                                   WHERE sku = %s''',
                                [it_qty, it_qty, it_qty, it_sku]
                            )
            except Exception as e:
                print(f"[ADMIN ERROR] Error al restaurar stock del pedido #{order_id}: {e}")

        db.commit()

        customer_email = order.get('email')
        if not customer_email and order.get('customer_id'):
            cur.execute("SELECT email FROM customers WHERE id = %s", [order['customer_id']])
            c_row = cur.fetchone()
            if c_row:
                customer_email = c_row.get('email')

        if customer_email:
            try:
                from ..mailer import send_order_cancelled_email
                send_order_cancelled_email(customer_email, {
                    'id': order['id'],
                    'nombre': order.get('nombre'),
                    'motivo_cancelacion': 'Cancelado por administración o tiempo límite de reserva expirado'
                })
            except Exception as e:
                print(f"[ADMIN ERROR] Error al enviar correo de cancelación: {e}")

    else:
        # status == 'nuevo' (vuelve a pendiente de pago)
        ok_stock, stock_err = _redecrement_stock_on_reactivate()
        if not ok_stock:
            db.close()
            flash(stock_err, 'error')
            return redirect(url_for('admin.pedidos'))
        cur.execute(
            '''UPDATE orders
               SET status = 'nuevo',
                   payment_status = 'pendiente',
                   dispatch_stage = 'pendiente_pago'
               WHERE id = %s''',
            [order_id]
        )
        db.commit()

    db.close()
    if status == 'pagado' and not was_paid:
        flash(f'Pago confirmado para el pedido #{order_id}. Ya está disponible en Despachos.', 'success')
    else:
        flash(f'Pedido #{order_id} marcado como {status}', 'success')
    return redirect(url_for('admin.pedidos'))


def _delete_orders_rows(cur, order_rows, restore_stock=True):
    """Elimina pedidos y limpia referencias asociadas (stock, puntos, cupones, canjes, logs)."""
    if not order_rows:
        return 0

    order_ids = [int(o['id']) for o in order_rows if o.get('id') is not None]
    if not order_ids:
        return 0

    for o in order_rows:
        is_cancelled = (
            o.get('status') == 'cancelado'
            or o.get('payment_status') == 'cancelado'
        )
        if restore_stock and not is_cancelled and o.get('items_json'):
            try:
                items = json.loads(o['items_json'])
                if isinstance(items, list):
                    for it in items:
                        it_sku = str(it.get('sku') or '').strip()
                        it_qty = int(it.get('qty') or 1)
                        if it_sku and not it_sku.startswith('REW-') and it_qty > 0:
                            cur.execute(
                                '''UPDATE products
                                   SET stock = COALESCE(stock, 0) + %s,
                                       sales_count = GREATEST(0, COALESCE(sales_count, 0) - %s),
                                       popularity_score = GREATEST(0, COALESCE(popularity_score, 0) - (%s * 20))
                                   WHERE sku = %s''',
                                [it_qty, it_qty, it_qty, it_sku]
                            )
            except Exception as e:
                print(f"[ADMIN ERROR] Error restaurando stock al eliminar pedido #{o.get('id')}: {e}")

        pts_earned = int(o.get('puntos_ganados') or 0)
        if o.get('customer_id') and pts_earned > 0:
            try:
                cur.execute(
                    'UPDATE customers SET puntos = GREATEST(0, COALESCE(puntos, 0) - %s) WHERE id = %s',
                    [pts_earned, o['customer_id']]
                )
            except Exception as e:
                print(f"[ADMIN ERROR] Error revirtiendo puntos al eliminar pedido #{o.get('id')}: {e}")

        if o.get('cupon_codigo'):
            try:
                cur.execute(
                    'UPDATE coupons SET usos_actuales = GREATEST(0, COALESCE(usos_actuales, 0) - 1) WHERE codigo = %s',
                    [o['cupon_codigo']]
                )
            except Exception as e:
                print(f"[ADMIN ERROR] Error revirtiendo uso de cupón al eliminar pedido #{o.get('id')}: {e}")

    ph = ','.join(['%s'] * len(order_ids))

    # Limpiar referencias en tablas dependientes
    for cleanup_sql in (
        f'DELETE FROM customer_points_history WHERE order_id IN ({ph})',
        f"UPDATE customer_reward_redemptions SET order_id = NULL, estado = 'disponible' WHERE order_id IN ({ph})",
        f'DELETE FROM coupon_usages WHERE order_id IN ({ph})',
        f'DELETE FROM email_logs WHERE order_id IN ({ph})',
    ):
        try:
            cur.execute(cleanup_sql, order_ids)
        except Exception as e:
            print(f"[ADMIN WARN] Limpieza parcial al eliminar pedidos {order_ids}: {e}")

    cur.execute(f'DELETE FROM orders WHERE id IN ({ph})', order_ids)
    return len(order_ids)


@admin_bp.route('/pedidos/<int:order_id>/eliminar', methods=['POST'])
@require_login
def eliminar_pedido(order_id):
    rs_vals = request.form.getlist('restore_stock')
    restore_stock = ('1' in rs_vals) if rs_vals else True
    db = get_db()
    try:
        cur = db.cursor(dictionary=True)
        cur.execute('SELECT * FROM orders WHERE id = %s', [order_id])
        order = cur.fetchone()
        if not order:
            flash(f'Pedido #{order_id} no encontrado.', 'error')
            return redirect(url_for('admin.pedidos'))

        _delete_orders_rows(cur, [order], restore_stock=restore_stock)
        db.commit()
        flash(f'Pedido #{order_id} eliminado permanentemente.', 'success')
    except Exception as e:
        flash(f'Error al eliminar el pedido #{order_id}: {e}', 'error')
    finally:
        try:
            db.close()
        except Exception:
            pass
    return redirect(url_for('admin.pedidos'))


@admin_bp.route('/pedidos/eliminar-masivo', methods=['POST'])
@require_login
def eliminar_pedidos_masivo():
    mode = (request.form.get('mode') or '').strip().lower()
    rs_vals = request.form.getlist('restore_stock')
    restore_stock = ('1' in rs_vals) if rs_vals else False

    db = get_db()
    try:
        cur = db.cursor(dictionary=True)
        rows = []
        desc_label = ''

        if mode == 'lte':
            raw_max = (request.form.get('max_id') or '').strip()
            if not raw_max.isdigit() or int(raw_max) < 1:
                flash('Ingresa un número de pedido válido (ej: 6).', 'error')
                return redirect(url_for('admin.pedidos'))
            max_id = int(raw_max)
            cur.execute('SELECT * FROM orders WHERE id <= %s ORDER BY id ASC', [max_id])
            rows = cur.fetchall()
            desc_label = f'desde el pedido #{max_id} hacia abajo (ID ≤ {max_id})'
        elif mode == 'selected':
            raw_ids = request.form.getlist('order_ids')
            selected_ids = sorted({int(x) for x in raw_ids if str(x).strip().isdigit() and int(x) > 0})
            if not selected_ids:
                flash('Selecciona al menos un pedido para eliminar.', 'error')
                return redirect(url_for('admin.pedidos'))
            ph = ','.join(['%s'] * len(selected_ids))
            cur.execute(f'SELECT * FROM orders WHERE id IN ({ph}) ORDER BY id ASC', selected_ids)
            rows = cur.fetchall()
            desc_label = 'seleccionados'
        else:
            flash('Modo de eliminación no válido.', 'error')
            return redirect(url_for('admin.pedidos'))

        if not rows:
            flash('No se encontraron pedidos que coincidan para eliminar.', 'error')
            return redirect(url_for('admin.pedidos'))

        deleted_count = _delete_orders_rows(cur, rows, restore_stock=restore_stock)
        db.commit()
        flash(f'Se eliminaron {deleted_count} pedido(s) {desc_label} permanentemente.', 'success')
    except Exception as e:
        flash(f'Error al eliminar pedidos: {e}', 'error')
    finally:
        try:
            db.close()
        except Exception:
            pass
    return redirect(url_for('admin.pedidos'))

@admin_bp.route('/export/xlsx')
@require_login
def export_xlsx():
    skus = request.args.get('skus', '').split(',')
    if not skus or skus == ['']:
        flash('Seleccioná al menos un producto', 'error')
        return redirect(url_for('admin.admin_productos'))

    db = get_db()
    cur = db.cursor(dictionary=True)
    placeholders = ','.join(['%s'] * len(skus))
    # Optimized: Removed JOIN prices
    cur.execute(f'''
        SELECT p.sku, p.nombre, p.linea, p.ean, p.genero, p.formato, p.precio_mayorista AS precio
        FROM products p
        WHERE p.sku IN ({placeholders})
        ORDER BY p.linea, p.nombre
    ''', skus)
    rows = cur.fetchall()
    db.close()

    import pandas as pd
    from io import BytesIO
    df = pd.DataFrame(rows)
    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Precios')
    output.seek(0)
    resp = make_response(output.getvalue())
    resp.headers['Content-Type'] = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    resp.headers['Content-Disposition'] = 'attachment; filename=lista_precios.xlsx'
    return resp

from .admin_extra import *
from .admin_retail import *


@admin_bp.route('/admin/sync-shopify-variants')
@require_login
def sync_shopify_variants():
    import urllib.request, json
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'shopify_shop'")
    s_row = cur.fetchone()
    shop = (s_row['setting_value'] if s_row else 'dcw11w-0p.myshopify.com').replace('https://', '').replace('http://', '').strip('/')
    if not shop: shop = 'dcw11w-0p.myshopify.com'
    
    sku_map = {}
    for page in range(1, 10):
        try:
            url = f"https://{shop}/products.json?limit=250&page={page}"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode())
                prods = data.get('products', [])
                if not prods:
                    break
                for p in prods:
                    for v in p.get('variants', []):
                        if v.get('sku'):
                            sku_map[v.get('sku').strip().upper()] = str(v.get('id'))
        except Exception:
            break
            
    updated = 0
    for sku, vid in sku_map.items():
        cur.execute("UPDATE products SET shopify_variant_id = %s WHERE sku = %s", [vid, sku])
        if cur.rowcount > 0:
            updated += 1
    db.commit()
    flash(f'¡Variantes de Shopify actualizadas! Se vincularon {updated} productos de {len(sku_map)} encontrados en Shopify.', 'success')
    return redirect(url_for('admin.admin_inventario'))


@admin_bp.route('/admin/sync-shopify', methods=['GET', 'POST'])
@require_login
def sync_shopify():
    from ..shopify_api import sync_catalog_to_shopify, get_shopify_credentials
    db = get_db()
    shop, token = get_shopify_credentials(db)
    
    if not token:
        flash('Primero conecta Shopify con el Access Token para autorizar la API.', 'error')
        return redirect(url_for('admin.admin_inventario'))
        
    limit = request.args.get('limit', 100, type=int)
    success, errors_count, error_msgs = sync_catalog_to_shopify(db=db, limit=limit)
    if errors_count == 0:
        flash(f'¡Sincronización exitosa con Shopify! {success} productos sincronizados con EAN y metacampos.', 'success')
    else:
        sample_err = f" (Ej: {error_msgs[0]})" if error_msgs else ""
        flash(f'Sincronización con Shopify: {success} exitosos, {errors_count} con alertas{sample_err}.', 'warning')
    return redirect(url_for('admin.admin_inventario'))


@admin_bp.route('/admin/productos/<sku>/sync-shopify', methods=['POST'])
@require_login
def admin_producto_sync_shopify(sku):
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute("""
        SELECT sku, ean, nombre, linea, genero, formato, aroma_family,
               precio_mayorista, precio_venta, stock, imagen, aromas,
               shopify_product_id, shopify_variant_id
        FROM products WHERE sku = %s
    """, [sku])
    prod = cur.fetchone()
    if not prod:
        flash(f"Producto con SKU '{sku}' no encontrado.", 'error')
        return redirect(url_for('admin.admin_inventario'))

    from ..shopify_api import sync_product_to_shopify
    ok, prod_id, var_id, err = sync_product_to_shopify(prod, db=db)
    if ok:
        flash(f"'{prod['nombre']}' sincronizado con Shopify exitosamente (ID: {prod_id}).", 'success')
    else:
        flash(f"Error sincronizando '{prod['nombre']}' con Shopify: {err}", 'error')

    return redirect(request.referrer or url_for('admin.admin_inventario'))

@admin_bp.route('/admin/export/shopify-csv')
@require_login
def export_shopify_csv():
    import csv, io, re
    from ..db import _get_margen
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('''SELECT sku, ean, nombre, linea, genero, formato, precio_mayorista, precio_venta, stock, imagen, aroma_family
                   FROM products
                   WHERE is_active = 1 AND stock > 0
                   ORDER BY linea, nombre''')
    products = cur.fetchall()
    margen = _get_margen(db)

    output = io.StringIO()
    writer = csv.writer(output)
    headers = [
        'Handle', 'Title', 'Body (HTML)', 'Vendor', 'Product Category', 'Type', 'Tags',
        'Published', 'Option1 Name', 'Option1 Value', 'Variant SKU', 'Variant Grams',
        'Variant Inventory Tracker', 'Variant Qty', 'Variant Inventory Policy',
        'Variant Fulfillment Service', 'Variant Price', 'Variant Compare At Price',
        'Variant Requires Shipping', 'Variant Taxable', 'Variant Barcode', 'Image Src', 'Image Position',
        'Status',
        'EAN (product.metafields.facts.ean)',
        'Familia Olfativa (product.metafields.custom.aroma_family)',
        'Concentracion (product.metafields.custom.concentracion)'
    ]
    writer.writerow(headers)

    for p in products:
        p_price = p.get('precio_venta')
        if not p_price and p.get('precio_mayorista'):
            p_price = int(round((p['precio_mayorista'] * (1 + margen / 100) + 10) / 1000) * 1000 - 10)
        p_price = p_price or 0
        if p_price <= 0:
            continue

        handle = re.sub(r'[^a-z0-9]+', '-', (p['nombre'] or p['sku']).lower()).strip('-')
        writer.writerow([
            handle,
            p['nombre'],
            f"<p>Perfume original {p['linea']}. Familia: {p['aroma_family'] or 'Exclusiva'}.</p>",
            p['linea'] or 'Siyash',
            'Health & Beauty > Personal Care > Cosmetics > Perfumes & Colognes',
            'Perfume',
            f"{p['linea']}, {p['aroma_family'] or ''}, {p.get('genero') or ''}".strip(', '),
            'TRUE',
            'Title', 'Default Title',
            p['sku'],
            '500',
            'shopify',
            p['stock'],
            'deny',
            'manual',
            p_price,
            '',
            'TRUE',
            'TRUE',
            p.get('ean') or '',
            p['imagen'] or '',
            '1' if p['imagen'] else '',
            'active',
            p.get('ean') or '',
            p.get('aroma_family') or '',
            p.get('formato') or ''
        ])

    output.seek(0)
    resp = make_response(output.getvalue())
    resp.headers['Content-Type'] = 'text/csv; charset=utf-8'
    resp.headers['Content-Disposition'] = 'attachment; filename=productos_siyash_shopify.csv'
    return resp


@admin_bp.route('/admin/premios', methods=['GET', 'POST'])
@require_login
def admin_premios():
    db = get_db()
    cur = db.cursor(dictionary=True)

    if request.method == 'POST':
        nombre = (request.form.get('nombre') or '').strip()
        descripcion = (request.form.get('descripcion') or '').strip()
        imagen = (request.form.get('imagen') or '').strip()
        try:
            puntos_requeridos = int(request.form.get('puntos_requeridos', 0))
        except (ValueError, TypeError):
            puntos_requeridos = 0
        try:
            stock = int(request.form.get('stock', 999))
        except (ValueError, TypeError):
            stock = 999

        if not nombre:
            flash('El nombre del premio es obligatorio.', 'error')
            return redirect(url_for('admin.admin_premios'))
        if puntos_requeridos <= 0:
            flash('Los puntos requeridos deben ser un número positivo.', 'error')
            return redirect(url_for('admin.admin_premios'))
        if stock < 0:
            stock = 0

        cur.execute(
            '''INSERT INTO rewards (nombre, descripcion, puntos_requeridos, imagen, stock, is_active)
               VALUES (%s, %s, %s, %s, %s, 1)''',
            [nombre, descripcion, puntos_requeridos, imagen or '/static/img/LogoSiyash-01-t.png', stock]
        )
        if hasattr(db, 'commit'):
            db.commit()
        flash(f"Premio '{nombre}' creado correctamente.", 'success')
        return redirect(url_for('admin.admin_premios'))

    # GET: List rewards with redemption stats
    cur.execute(
        '''SELECT r.*,
                  COUNT(crr.id) AS total_canjes,
                  SUM(CASE WHEN crr.estado = 'disponible' THEN 1 ELSE 0 END) AS canjes_disponibles,
                  SUM(CASE WHEN crr.estado = 'aplicado_en_pedido' THEN 1 ELSE 0 END) AS canjes_aplicados
           FROM rewards r
           LEFT JOIN customer_reward_redemptions crr ON crr.reward_id = r.id
           GROUP BY r.id
           ORDER BY r.puntos_requeridos ASC, r.id DESC'''
    )
    rewards = cur.fetchall()

    # General redemption stats
    cur.execute(
        '''SELECT COUNT(*) AS total_canjes,
                  SUM(CASE WHEN estado = 'disponible' THEN 1 ELSE 0 END) AS disponibles,
                  SUM(CASE WHEN estado = 'aplicado_en_pedido' THEN 1 ELSE 0 END) AS aplicados,
                  COALESCE(SUM(puntos_gastados), 0) AS total_puntos_canjeados
           FROM customer_reward_redemptions'''
    )
    stats = cur.fetchone() or {'total_canjes': 0, 'disponibles': 0, 'aplicados': 0, 'total_puntos_canjeados': 0}

    # Recent redemptions list (last 30)
    cur.execute(
        '''SELECT crr.id, crr.codigo_canje, crr.puntos_gastados, crr.estado, crr.order_id, crr.created_at,
                  c.nombre AS cliente_nombre, c.email AS cliente_email,
                  r.nombre AS premio_nombre
           FROM customer_reward_redemptions crr
           JOIN customers c ON c.id = crr.customer_id
           JOIN rewards r ON r.id = crr.reward_id
           ORDER BY crr.created_at DESC LIMIT 30'''
    )
    recent_redemptions = cur.fetchall()

    return render_template('admin_premios.html', rewards=rewards, stats=stats, recent_redemptions=recent_redemptions)


@admin_bp.route('/admin/premios/<int:reward_id>/toggle', methods=['POST'])
@require_login
def admin_premio_toggle(reward_id):
    db = get_db()
    cur = db.cursor()
    cur.execute('UPDATE rewards SET is_active = 1 - is_active WHERE id = %s', [reward_id])
    if hasattr(db, 'commit'):
        db.commit()
    flash('Estado del premio actualizado.', 'success')
    return redirect(url_for('admin.admin_premios'))


@admin_bp.route('/admin/premios/<int:reward_id>/eliminar', methods=['POST'])
@require_login
def admin_premio_eliminar(reward_id):
    db = get_db()
    cur = db.cursor()
    cur.execute('DELETE FROM rewards WHERE id = %s', [reward_id])
    if hasattr(db, 'commit'):
        db.commit()
    flash('Premio eliminado exitosamente.', 'success')
    return redirect(url_for('admin.admin_premios'))


@admin_bp.route('/admin/cupones', methods=['GET', 'POST'])
@require_login
def admin_cupones():
    db = get_db()
    cur = db.cursor(dictionary=True)

    if request.method == 'POST':
        codigo = (request.form.get('codigo') or '').strip().upper()
        tipo = (request.form.get('tipo') or '').strip().lower()
        customer_id_raw = (request.form.get('customer_id') or '').strip()
        valido_hasta_raw = (request.form.get('valido_hasta') or '').strip()

        try:
            valor = int(request.form.get('valor', 0))
        except (ValueError, TypeError):
            valor = 0

        try:
            minimo_compra = max(0, int(request.form.get('minimo_compra', 0) or 0))
        except (ValueError, TypeError):
            minimo_compra = 0

        limite_usos = None
        limite_usos_raw = (request.form.get('limite_usos') or '').strip()
        if limite_usos_raw:
            try:
                parsed_limite = int(limite_usos_raw)
                if parsed_limite > 0:
                    limite_usos = parsed_limite
            except (ValueError, TypeError):
                limite_usos = None

        customer_id = None
        if customer_id_raw and customer_id_raw not in ('', '0', 'none', 'todos'):
            try:
                customer_id = int(customer_id_raw)
            except (ValueError, TypeError):
                customer_id = None

        es_privado = 1 if request.form.get('es_privado') == '1' else 0
        solo_registrados = 1 if (request.form.get('solo_registrados') == '1' or customer_id is not None) else 0

        valido_hasta = None
        if valido_hasta_raw:
            try:
                # Handle YYYY-MM-DD or YYYY-MM-DDTHH:MM
                if 'T' in valido_hasta_raw:
                    valido_hasta = datetime.strptime(valido_hasta_raw, '%Y-%m-%dT%H:%M')
                else:
                    valido_hasta = datetime.strptime(valido_hasta_raw, '%Y-%m-%d').replace(hour=23, minute=59, second=59)
            except Exception:
                valido_hasta = None

        if not codigo:
            flash('El código del cupón es obligatorio.', 'error')
            return redirect(url_for('admin.admin_cupones'))

        if tipo not in ('porcentaje', 'monto_fijo'):
            flash('Tipo de cupón no válido. Selecciona Porcentaje o Monto Fijo.', 'error')
            return redirect(url_for('admin.admin_cupones'))

        if valor <= 0:
            flash('El valor del descuento debe ser mayor a 0.', 'error')
            return redirect(url_for('admin.admin_cupones'))

        if tipo == 'porcentaje' and (valor < 1 or valor > 100):
            flash('El porcentaje de descuento debe estar entre 1% y 100%.', 'error')
            return redirect(url_for('admin.admin_cupones'))

        cur.execute('SELECT id FROM coupons WHERE codigo = %s', [codigo])
        if cur.fetchone():
            flash(f"El cupón con código '{codigo}' ya existe.", 'error')
            return redirect(url_for('admin.admin_cupones'))

        cur.execute(
            '''INSERT INTO coupons (codigo, tipo, valor, minimo_compra, limite_usos, customer_id, valido_hasta, is_active, es_privado, solo_registrados)
               VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s, %s)''',
            [codigo, tipo, valor, minimo_compra, limite_usos, customer_id, valido_hasta, es_privado, solo_registrados]
        )
        coupon_id = cur.lastrowid
        if hasattr(db, 'commit'):
            db.commit()

        shopify_msg = ""
        try:
            from ..shopify_api import sync_coupon_to_shopify
            ok_sh, rule_id, code_id, err_sh = sync_coupon_to_shopify({
                'id': coupon_id,
                'codigo': codigo,
                'tipo': tipo,
                'valor': valor,
                'minimo_compra': minimo_compra,
                'limite_usos': limite_usos,
                'valido_hasta': valido_hasta,
                'is_active': 1
            }, db=db)
            if ok_sh:
                shopify_msg = " y sincronizado con Shopify exitosamente."
            elif err_sh:
                shopify_msg = f" (Aviso Shopify: {err_sh})."
        except Exception as e:
            shopify_msg = f" (No se pudo conectar con Shopify: {e})."

        flash(f"Cupón '{codigo}' creado{shopify_msg}", 'success' if "exitosamente" in shopify_msg or not shopify_msg else 'warning')
        return redirect(url_for('admin.admin_cupones'))

    # GET: List coupons with customer info
    cur.execute(
        '''SELECT c.*, cust.nombre AS customer_nombre, cust.email AS customer_email
           FROM coupons c
           LEFT JOIN customers cust ON cust.id = c.customer_id
           ORDER BY c.created_at DESC'''
    )
    coupons = cur.fetchall()

    # KPI stats
    cur.execute(
        '''SELECT COUNT(*) AS total_cupones,
                  SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END) AS activos,
                  COALESCE(SUM(usos_actuales), 0) AS total_usos
           FROM coupons'''
    )
    coupon_stats = cur.fetchone() or {'total_cupones': 0, 'activos': 0, 'total_usos': 0}

    cur.execute(
        '''SELECT COUNT(*) AS total_usos_reg,
                  COALESCE(SUM(descuento_aplicado), 0) AS total_descontado
           FROM coupon_usages'''
    )
    usage_stats = cur.fetchone() or {'total_usos_reg': 0, 'total_descontado': 0}

    kpi = {
        'total_activos': int(coupon_stats.get('activos') or 0),
        'total_usos': int(coupon_stats.get('total_usos') or usage_stats.get('total_usos_reg') or 0),
        'total_descontado': int(usage_stats.get('total_descontado') or 0)
    }

    # Customers list for dropdown
    cur.execute('SELECT id, nombre, email FROM customers WHERE is_active = 1 ORDER BY nombre ASC')
    customers = cur.fetchall()

    # Recent coupon usages (last 30)
    cur.execute(
        '''SELECT cu.id, cu.descuento_aplicado, cu.order_id, cu.created_at,
                  c.codigo AS coupon_codigo, c.tipo AS coupon_tipo,
                  cust.nombre AS customer_nombre, cust.email AS customer_email
           FROM coupon_usages cu
           JOIN coupons c ON c.id = cu.coupon_id
           LEFT JOIN customers cust ON cust.id = cu.customer_id
           ORDER BY cu.created_at DESC LIMIT 30'''
    )
    recent_usages = cur.fetchall()

    return render_template(
        'admin_cupones.html',
        coupons=coupons,
        kpi=kpi,
        customers=customers,
        recent_usages=recent_usages
    )


@admin_bp.route('/admin/cupones/<int:coupon_id>/toggle', methods=['POST'])
@require_login
def admin_cupon_toggle(coupon_id):
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('SELECT * FROM coupons WHERE id = %s', [coupon_id])
    coupon = cur.fetchone()
    if not coupon:
        flash('Cupón no encontrado.', 'error')
        return redirect(url_for('admin.admin_cupones'))

    new_status = 0 if coupon['is_active'] else 1
    cur.execute('UPDATE coupons SET is_active = %s WHERE id = %s', [new_status, coupon_id])
    if hasattr(db, 'commit'):
        db.commit()

    coupon['is_active'] = new_status
    try:
        from ..shopify_api import sync_coupon_to_shopify
        sync_coupon_to_shopify(coupon, db=db)
    except Exception:
        pass

    flash(f"Cupón '{coupon['codigo']}' {'activado y sincronizado con Shopify' if new_status else 'desactivado'}.", 'success')
    return redirect(url_for('admin.admin_cupones'))


@admin_bp.route('/admin/cupones/<int:coupon_id>/visibilidad', methods=['POST'])
@require_login
def admin_cupon_visibilidad(coupon_id):
    action = (request.form.get('field') or 'es_privado').strip()
    db = get_db()
    cur = None
    try:
        cur = db.cursor(dictionary=True)
        cur.execute('SELECT * FROM coupons WHERE id = %s', [coupon_id])
        coupon = cur.fetchone()
        if not coupon:
            flash('Cupón no encontrado.', 'error')
            return redirect(url_for('admin.admin_cupones'))

        if action == 'solo_registrados':
            new_val = 0 if coupon.get('solo_registrados') else 1
            cur.execute('UPDATE coupons SET solo_registrados = %s WHERE id = %s', [new_val, coupon_id])
            db.commit()
            msg = (
                f"Cupón '{coupon['codigo']}' ahora exige usuario registrado (sesión iniciada)."
                if new_val
                else f"Cupón '{coupon['codigo']}' ahora permite compras sin registro."
            )
        else:
            new_val = 0 if coupon.get('es_privado') else 1
            cur.execute('UPDATE coupons SET es_privado = %s WHERE id = %s', [new_val, coupon_id])
            db.commit()
            msg = (
                f"Cupón '{coupon['codigo']}' marcado como PRIVADO (oculto de 'Mis Cupones'; solo válido ingresando el código)."
                if new_val
                else f"Cupón '{coupon['codigo']}' marcado como PÚBLICO (visible en 'Mis Cupones')."
            )
        flash(msg, 'success')
        return redirect(url_for('admin.admin_cupones'))
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        db.close()


@admin_bp.route('/admin/cupones/<int:coupon_id>/eliminar', methods=['POST'])
@require_login
def admin_cupon_eliminar(coupon_id):
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('SELECT * FROM coupons WHERE id = %s', [coupon_id])
    coupon = cur.fetchone()
    if coupon and coupon.get('shopify_price_rule_id'):
        try:
            from ..shopify_api import delete_coupon_from_shopify
            delete_coupon_from_shopify(coupon['shopify_price_rule_id'], db=db)
        except Exception:
            pass
    cur.execute('DELETE FROM coupons WHERE id = %s', [coupon_id])
    if hasattr(db, 'commit'):
        db.commit()
    flash(f"Cupón '{coupon['codigo'] if coupon else coupon_id}' eliminado exitosamente.", 'success')
    return redirect(url_for('admin.admin_cupones'))


@admin_bp.route('/admin/cupones/<int:coupon_id>/sync-shopify', methods=['POST'])
@require_login
def admin_cupon_sync_shopify(coupon_id):
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('SELECT * FROM coupons WHERE id = %s', [coupon_id])
    coupon = cur.fetchone()
    if not coupon:
        flash('Cupón no encontrado.', 'error')
        return redirect(url_for('admin.admin_cupones'))

    try:
        from ..shopify_api import sync_coupon_to_shopify
        ok, rule_id, code_id, err = sync_coupon_to_shopify(coupon, db=db)
        if ok:
            flash(f"Cupón '{coupon['codigo']}' sincronizado con Shopify exitosamente.", 'success')
        else:
            flash(f"Error sincronizando '{coupon['codigo']}' con Shopify: {err}", 'error')
    except Exception as e:
        flash(f"Excepción al conectar con Shopify: {e}", 'error')

    return redirect(url_for('admin.admin_cupones'))



@admin_bp.route('/admin/cyber')
@require_login
def admin_cyber():
    db = get_db()
    cur = db.cursor(dictionary=True)

    # 1. Setting cyber_mode_active
    cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'cyber_mode_active'")
    r_mode = cur.fetchone()
    cyber_mode_active = r_mode['setting_value'] if r_mode and r_mode.get('setting_value') else '0'

    # 2. Total views
    cur.execute("SELECT COALESCE(SUM(views_count), 0) AS total_views FROM product_views")
    r_views = cur.fetchone()
    total_views = int(r_views['total_views']) if r_views else 0

    # 3. Total products in promo cyber
    cur.execute("SELECT COUNT(*) AS total_cyber FROM products WHERE en_cyber = 1")
    r_cyber = cur.fetchone()
    total_cyber_products = int(r_cyber['total_cyber']) if r_cyber else 0

    # 4. Most viewed products (Top 50)
    cur.execute('''
        SELECT pv.sku, pv.views_count, pv.last_viewed,
               p.nombre, p.linea, p.stock, p.precio_venta, p.imagen,
               COALESCE(p.en_cyber, 0) AS en_cyber,
               COALESCE(p.descuento_cyber_pct, 0) AS descuento_cyber_pct
        FROM product_views pv
        JOIN products p ON p.sku = pv.sku
        ORDER BY pv.views_count DESC
        LIMIT 50
    ''')
    most_viewed = cur.fetchall()
    top_viewed = most_viewed[0] if most_viewed else None

    # 5. Best sellers aggregated from confirmed/paid orders only
    cur.execute("""
        SELECT items_json FROM orders
        WHERE (COALESCE(payment_status, '') = 'pagado' OR COALESCE(status, '') IN ('pagado', 'procesando', 'completado'))
          AND COALESCE(status, '') != 'cancelado'
          AND COALESCE(payment_status, '') != 'reembolsado'
    """)
    orders_rows = cur.fetchall()
    sales_by_sku = {}
    for row in orders_rows:
        raw = row.get('items_json')
        if not raw:
            continue
        try:
            items = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(items, list):
                for it in items:
                    sku = it.get('sku')
                    if not sku or str(sku).startswith('REW-'):
                        continue
                    qty = int(it.get('qty') or 1)
                    precio = int(it.get('precio') or 0)
                    if sku not in sales_by_sku:
                        sales_by_sku[sku] = {
                            'sku': sku,
                            'nombre': it.get('nombre', sku),
                            'linea': it.get('linea', ''),
                            'units_sold': 0,
                            'revenue': 0,
                            'imagen': None,
                            'stock': 0,
                            'precio_venta': precio,
                            'en_cyber': 0,
                            'descuento_cyber_pct': 0
                        }
                    sales_by_sku[sku]['units_sold'] += qty
                    sales_by_sku[sku]['revenue'] += (precio * qty)
        except Exception:
            pass

    # Enrich sales with current product info
    if sales_by_sku:
        skus = list(sales_by_sku.keys())
        format_strings = ','.join(['%s'] * len(skus))
        cur.execute(f'''
            SELECT sku, nombre, linea, imagen, stock, precio_venta,
                   COALESCE(en_cyber, 0) AS en_cyber,
                   COALESCE(descuento_cyber_pct, 0) AS descuento_cyber_pct
            FROM products WHERE sku IN ({format_strings})
        ''', skus)
        p_map = {p['sku']: p for p in cur.fetchall()}
        for sku, s in sales_by_sku.items():
            if sku in p_map:
                p_info = p_map[sku]
                s['nombre'] = p_info['nombre'] or s['nombre']
                s['linea'] = p_info['linea'] or s['linea']
                s['imagen'] = p_info['imagen']
                s['stock'] = p_info['stock']
                s['precio_venta'] = p_info['precio_venta']
                s['en_cyber'] = p_info['en_cyber']
                s['descuento_cyber_pct'] = p_info['descuento_cyber_pct']

    top_sellers = sorted(sales_by_sku.values(), key=lambda x: x['units_sold'], reverse=True)[:20]
    top_seller = top_sellers[0] if top_sellers else None

    # Available brands with active stock
    cur.execute('''
        SELECT DISTINCT linea, COUNT(*) AS cnt
        FROM products 
        WHERE linea IS NOT NULL AND linea != '' AND is_active = 1 AND stock > 0
        GROUP BY linea 
        ORDER BY linea ASC
    ''')
    brands = cur.fetchall()

    return render_template(
        'admin_cyber.html',
        cyber_mode_active=cyber_mode_active,
        total_views=total_views,
        total_cyber_products=total_cyber_products,
        top_viewed=top_viewed,
        top_seller=top_seller,
        most_viewed=most_viewed,
        top_sellers=top_sellers,
        brands=brands
    )


@admin_bp.route('/admin/cyber/toggle-modo', methods=['POST'])
@require_login
def admin_cyber_toggle_modo():
    from .store import clear_store_cache, clear_settings_cache
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'cyber_mode_active'")
    r = cur.fetchone()
    current = r['setting_value'] if r and r.get('setting_value') else '0'
    new_val = '0' if current == '1' else '1'
    set_setting(db, 'cyber_mode_active', new_val)
    if new_val == '1':
        set_setting(db, 'navidad_mode_active', '0')
    clear_store_cache()
    clear_settings_cache()
    msg = '🔥 Modo Cyber GLOBAL ACTIVADO para toda la tienda.' if new_val == '1' else 'Modo Cyber GLOBAL Desactivado.'
    flash(msg, 'success')
    return redirect(url_for('admin.admin_cyber'))


@admin_bp.route('/admin/cyber/aplicar-masivo', methods=['POST'])
@require_login
def admin_cyber_aplicar_masivo():
    from .store import clear_store_cache
    target = (request.form.get('target') or '').strip()
    try:
        descuento_pct = int(request.form.get('descuento_pct') or 15)
    except (ValueError, TypeError):
        descuento_pct = 15
    descuento_pct = max(1, min(90, descuento_pct))

    db = get_db()
    cur = db.cursor()
    updated_count = 0

    if target == 'all':
        cur.execute('''
            UPDATE products 
            SET en_cyber = 1, descuento_cyber_pct = %s 
            WHERE stock > 0 AND is_active = 1
        ''', [descuento_pct])
        updated_count = cur.rowcount
    elif target == 'top_views':
        cur_d = db.cursor(dictionary=True)
        cur_d.execute('''
            SELECT pv.sku 
            FROM product_views pv
            JOIN products p ON p.sku = pv.sku
            WHERE p.stock > 0 AND p.is_active = 1
            ORDER BY pv.views_count DESC
            LIMIT 20
        ''')
        skus = [r['sku'] for r in cur_d.fetchall()]
        cur_d.close()
        if skus:
            fmt = ','.join(['%s'] * len(skus))
            cur.execute(f'''
                UPDATE products 
                SET en_cyber = 1, descuento_cyber_pct = %s 
                WHERE sku IN ({fmt})
            ''', [descuento_pct] + skus)
            updated_count = cur.rowcount
    elif target.startswith('brand:'):
        brand_name = target[6:]
        cur.execute('''
            UPDATE products 
            SET en_cyber = 1, descuento_cyber_pct = %s 
            WHERE linea = %s AND stock > 0 AND is_active = 1
        ''', [descuento_pct, brand_name])
        updated_count = cur.rowcount
    else:
        flash('Selección de objetivo no válida.', 'error')
        return redirect(url_for('admin.admin_cyber'))

    if hasattr(db, 'commit'):
        db.commit()
    clear_store_cache()
    flash(f'¡Éxito! Se aplicó {descuento_pct}% OFF Cyber a {updated_count} producto(s).', 'success')
    return redirect(url_for('admin.admin_cyber'))


@admin_bp.route('/admin/cyber/producto/<path:sku>', methods=['POST'])
@require_login
def admin_cyber_producto_toggle(sku):
    from .store import clear_store_cache
    en_cyber = request.form.get('en_cyber', '0')
    try:
        descuento_pct = int(request.form.get('descuento_pct') or 15)
    except (ValueError, TypeError):
        descuento_pct = 15
    descuento_pct = max(1, min(90, descuento_pct))

    db = get_db()
    cur = db.cursor()
    if en_cyber == '1':
        cur.execute('UPDATE products SET en_cyber = 1, descuento_cyber_pct = %s WHERE sku = %s', [descuento_pct, sku])
        flash(f'Producto {sku} agregado a Cyber con {descuento_pct}% OFF.', 'success')
    else:
        cur.execute('UPDATE products SET en_cyber = 0, descuento_cyber_pct = 0 WHERE sku = %s', [sku])
        flash(f'Producto {sku} retirado de la promoción Cyber.', 'success')
    if hasattr(db, 'commit'):
        db.commit()
    clear_store_cache()
    return redirect(url_for('admin.admin_cyber'))


@admin_bp.route('/admin/cyber/limpiar-todo', methods=['POST'])
@require_login
def admin_cyber_limpiar_todo():
    from .store import clear_store_cache, clear_settings_cache
    db = get_db()
    cur = db.cursor()
    cur.execute('UPDATE products SET en_cyber = 0, descuento_cyber_pct = 0')
    set_setting(db, 'cyber_mode_active', '0')
    if hasattr(db, 'commit'):
        db.commit()
    clear_store_cache()
    clear_settings_cache()
    flash('🚨 Campaña Cyber apagada: todos los productos volvieron a sus precios estándar.', 'success')
    return redirect(url_for('admin.admin_cyber'))


# -------------------------------------------------------------
# MODO NAVIDEÑO & OFERTAS DE TEMPORADA
# -------------------------------------------------------------

@admin_bp.route('/admin/navidad')
@require_login
def admin_navidad():
    db = get_db()
    cur = db.cursor(dictionary=True)

    # 1. Settings
    cur.execute(
        "SELECT setting_key, setting_value FROM settings WHERE setting_key IN ('navidad_mode_active', 'navidad_snow_enabled', 'cyber_mode_active')"
    )
    settings_map = {r['setting_key']: r['setting_value'] for r in (cur.fetchall() or [])}
    navidad_mode_active = str(settings_map.get('navidad_mode_active') or '0')
    navidad_snow_enabled = str(settings_map['navidad_snow_enabled']) if settings_map.get('navidad_snow_enabled') is not None else '1'
    cyber_mode_active = str(settings_map.get('cyber_mode_active') or '0')

    # 2. Total views
    cur.execute("SELECT COALESCE(SUM(views_count), 0) AS total_views FROM product_views")
    r_views = cur.fetchone()
    total_views = int(r_views['total_views']) if r_views else 0

    # 3. Total products & avg discount in promo Navidad
    cur.execute('''
        SELECT COUNT(*) AS total_navidad,
               COALESCE(ROUND(AVG(CASE WHEN descuento_navidad_pct > 0 THEN descuento_navidad_pct END), 0), 0) AS avg_navidad_pct
        FROM products
        WHERE en_navidad = 1
    ''')
    r_nav = cur.fetchone() or {}
    total_navidad_products = int(r_nav.get('total_navidad') or 0)
    avg_navidad_pct = int(float(r_nav.get('avg_navidad_pct') or 0))

    # 4. Most viewed products (Top 50)
    cur.execute('''
        SELECT pv.sku, pv.views_count, pv.last_viewed,
               p.nombre, p.linea, p.stock, p.precio_venta, p.imagen,
               COALESCE(p.en_navidad, 0) AS en_navidad,
               COALESCE(p.descuento_navidad_pct, 0) AS descuento_navidad_pct,
               COALESCE(p.en_cyber, 0) AS en_cyber,
               COALESCE(p.descuento_cyber_pct, 0) AS descuento_cyber_pct
        FROM product_views pv
        JOIN products p ON p.sku = pv.sku
        ORDER BY pv.views_count DESC
        LIMIT 50
    ''')
    most_viewed = cur.fetchall() or []
    top_viewed = most_viewed[0] if most_viewed else None

    # 5. Best sellers aggregated from confirmed/paid orders only
    cur.execute("""
        SELECT items_json FROM orders
        WHERE (COALESCE(payment_status, '') = 'pagado' OR COALESCE(status, '') IN ('pagado', 'procesando', 'completado'))
          AND COALESCE(status, '') != 'cancelado'
          AND COALESCE(payment_status, '') != 'reembolsado'
    """)
    orders_rows = cur.fetchall() or []
    sales_by_sku = {}
    for row in orders_rows:
        raw = row.get('items_json')
        if not raw:
            continue
        try:
            items = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(items, list):
                for it in items:
                    sku = it.get('sku')
                    if not sku or str(sku).startswith('REW-'):
                        continue
                    qty = int(it.get('qty') or 1)
                    precio = int(it.get('precio') or 0)
                    if sku not in sales_by_sku:
                        sales_by_sku[sku] = {
                            'sku': sku,
                            'nombre': it.get('nombre', sku),
                            'linea': it.get('linea', ''),
                            'units_sold': 0,
                            'revenue': 0,
                            'imagen': None,
                            'stock': 0,
                            'precio_venta': precio,
                            'en_navidad': 0,
                            'descuento_navidad_pct': 0,
                            'en_cyber': 0,
                            'descuento_cyber_pct': 0
                        }
                    sales_by_sku[sku]['units_sold'] += qty
                    sales_by_sku[sku]['revenue'] += (precio * qty)
        except Exception:
            pass

    if sales_by_sku:
        skus = list(sales_by_sku.keys())
        format_strings = ','.join(['%s'] * len(skus))
        cur.execute(f'''
            SELECT sku, nombre, linea, imagen, stock, precio_venta,
                   COALESCE(en_navidad, 0) AS en_navidad,
                   COALESCE(descuento_navidad_pct, 0) AS descuento_navidad_pct,
                   COALESCE(en_cyber, 0) AS en_cyber,
                   COALESCE(descuento_cyber_pct, 0) AS descuento_cyber_pct
            FROM products WHERE sku IN ({format_strings})
        ''', skus)
        p_map = {p['sku']: p for p in (cur.fetchall() or [])}
        for sku, s in sales_by_sku.items():
            if sku in p_map:
                p_info = p_map[sku]
                s['nombre'] = p_info['nombre'] or s['nombre']
                s['linea'] = p_info['linea'] or s['linea']
                s['imagen'] = p_info['imagen']
                s['stock'] = p_info['stock']
                s['precio_venta'] = p_info['precio_venta']
                s['en_navidad'] = p_info['en_navidad']
                s['descuento_navidad_pct'] = p_info['descuento_navidad_pct']
                s['en_cyber'] = p_info['en_cyber']
                s['descuento_cyber_pct'] = p_info['descuento_cyber_pct']

    top_sellers = sorted(sales_by_sku.values(), key=lambda x: x['units_sold'], reverse=True)[:20]
    top_seller = top_sellers[0] if top_sellers else None

    # 6. Available brands with active stock
    cur.execute('''
        SELECT DISTINCT linea, COUNT(*) AS cnt
        FROM products
        WHERE linea IS NOT NULL AND linea != '' AND is_active = 1 AND stock > 0
        GROUP BY linea
        ORDER BY linea ASC
    ''')
    brands = cur.fetchall() or []

    cur.close()
    if hasattr(db, 'close'):
        db.close()

    return render_template(
        'admin_navidad.html',
        navidad_mode_active=navidad_mode_active,
        navidad_snow_enabled=navidad_snow_enabled,
        cyber_mode_active=cyber_mode_active,
        total_views=total_views,
        total_navidad_products=total_navidad_products,
        avg_navidad_pct=avg_navidad_pct,
        top_viewed=top_viewed,
        top_seller=top_seller,
        most_viewed=most_viewed,
        top_sellers=top_sellers,
        brands=brands
    )


@admin_bp.route('/admin/navidad/toggle-modo', methods=['POST'])
@require_login
def admin_navidad_toggle_modo():
    from .store import clear_store_cache, clear_settings_cache
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'navidad_mode_active'")
    r = cur.fetchone()
    current = str(r['setting_value']) if r and r.get('setting_value') is not None else '0'
    new_val = '0' if current == '1' else '1'
    set_setting(db, 'navidad_mode_active', new_val)
    if new_val == '1':
        set_setting(db, 'cyber_mode_active', '0')
    clear_store_cache()
    clear_settings_cache()
    msg = 'Modo Navideño GLOBAL ACTIVADO para toda la tienda.' if new_val == '1' else 'Modo Navideño GLOBAL Desactivado.'
    flash(msg, 'success')
    return redirect(url_for('admin.admin_navidad'))


@admin_bp.route('/admin/navidad/toggle-nieve', methods=['POST'])
@require_login
def admin_navidad_toggle_nieve():
    from .store import clear_store_cache, clear_settings_cache
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'navidad_snow_enabled'")
    r = cur.fetchone()
    current = str(r['setting_value']) if r and r.get('setting_value') is not None else '1'
    new_val = '0' if current == '1' else '1'
    set_setting(db, 'navidad_snow_enabled', new_val)
    clear_store_cache()
    clear_settings_cache()
    msg = 'Efecto de nieve activado en la tienda.' if new_val == '1' else 'Efecto de nieve desactivado en la tienda.'
    flash(msg, 'success')
    return redirect(url_for('admin.admin_navidad'))


@admin_bp.route('/admin/navidad/aplicar-masivo', methods=['POST'])
@require_login
def admin_navidad_aplicar_masivo():
    from .store import clear_store_cache
    target = (request.form.get('target') or '').strip()
    try:
        descuento_pct = int(request.form.get('descuento_pct') or 15)
    except (ValueError, TypeError):
        descuento_pct = 15
    descuento_pct = max(1, min(90, descuento_pct))

    db = get_db()
    cur = db.cursor()
    updated_count = 0

    if target == 'all':
        cur.execute('''
            UPDATE products
            SET en_navidad = 1, descuento_navidad_pct = %s
            WHERE stock > 0 AND is_active = 1
        ''', [descuento_pct])
        updated_count = cur.rowcount
    elif target == 'top_views':
        cur_d = db.cursor(dictionary=True)
        cur_d.execute('''
            SELECT pv.sku
            FROM product_views pv
            JOIN products p ON p.sku = pv.sku
            WHERE p.stock > 0 AND p.is_active = 1
            ORDER BY pv.views_count DESC
            LIMIT 20
        ''')
        skus = [r['sku'] for r in (cur_d.fetchall() or [])]
        cur_d.close()
        if skus:
            fmt = ','.join(['%s'] * len(skus))
            cur.execute(f'''
                UPDATE products
                SET en_navidad = 1, descuento_navidad_pct = %s
                WHERE sku IN ({fmt})
            ''', [descuento_pct] + skus)
            updated_count = cur.rowcount
    elif target == 'top_sellers':
        cur_d = db.cursor(dictionary=True)
        cur_d.execute('''
            SELECT sku
            FROM products
            WHERE stock > 0 AND is_active = 1
            ORDER BY COALESCE(sales_count, 0) DESC, COALESCE(popularity_score, 0) DESC
            LIMIT 20
        ''')
        skus = [r['sku'] for r in (cur_d.fetchall() or [])]
        cur_d.close()
        if skus:
            fmt = ','.join(['%s'] * len(skus))
            cur.execute(f'''
                UPDATE products
                SET en_navidad = 1, descuento_navidad_pct = %s
                WHERE sku IN ({fmt})
            ''', [descuento_pct] + skus)
            updated_count = cur.rowcount
    elif target.startswith('brand:'):
        brand_name = target[6:]
        cur.execute('''
            UPDATE products
            SET en_navidad = 1, descuento_navidad_pct = %s
            WHERE linea = %s AND stock > 0 AND is_active = 1
        ''', [descuento_pct, brand_name])
        updated_count = cur.rowcount
    else:
        flash('Selección de objetivo no válida.', 'error')
        return redirect(url_for('admin.admin_navidad'))

    if hasattr(db, 'commit'):
        db.commit()
    clear_store_cache()
    flash(f'¡Éxito! Se aplicó {descuento_pct}% OFF Navideño a {updated_count} producto(s).', 'success')
    return redirect(url_for('admin.admin_navidad'))


@admin_bp.route('/admin/navidad/producto/<path:sku>', methods=['POST'])
@require_login
def admin_navidad_producto_toggle(sku):
    from .store import clear_store_cache
    en_navidad = request.form.get('en_navidad', '0')
    try:
        descuento_pct = int(request.form.get('descuento_pct') or 15)
    except (ValueError, TypeError):
        descuento_pct = 15
    descuento_pct = max(1, min(90, descuento_pct))

    db = get_db()
    cur = db.cursor()
    if en_navidad == '1':
        cur.execute('UPDATE products SET en_navidad = 1, descuento_navidad_pct = %s WHERE sku = %s', [descuento_pct, sku])
        flash(f'Producto {sku} agregado a Navidad con {descuento_pct}% OFF.', 'success')
    else:
        cur.execute('UPDATE products SET en_navidad = 0, descuento_navidad_pct = 0 WHERE sku = %s', [sku])
        flash(f'Producto {sku} retirado de la promoción Navideña.', 'success')
    if hasattr(db, 'commit'):
        db.commit()
    clear_store_cache()
    return redirect(url_for('admin.admin_navidad'))


@admin_bp.route('/admin/navidad/limpiar-todo', methods=['POST'])
@require_login
def admin_navidad_limpiar_todo():
    from .store import clear_store_cache, clear_settings_cache
    db = get_db()
    cur = db.cursor()
    cur.execute('UPDATE products SET en_navidad = 0, descuento_navidad_pct = 0')
    set_setting(db, 'navidad_mode_active', '0')
    if hasattr(db, 'commit'):
        db.commit()
    clear_store_cache()
    clear_settings_cache()
    flash('Campaña Navideña apagada: todos los productos volvieron a sus precios estándar.', 'success')
    return redirect(url_for('admin.admin_navidad'))


# -------------------------------------------------------------
# GESTIÓN DE USUARIOS / CLIENTES (CLUB SIYASH)
# -------------------------------------------------------------

@admin_bp.route('/admin/usuarios')
@require_login
def admin_usuarios():
    db = get_db()
    cur = db.cursor(dictionary=True)

    q = (request.args.get('q') or '').strip()
    status_filter = (request.args.get('status') or 'todos').strip()
    order_by = (request.args.get('order_by') or 'recientes').strip()

    sql = '''
        SELECT c.*,
               COUNT(DISTINCT o.id) AS total_pedidos,
               COALESCE(SUM(o.total), 0) AS total_gastado,
               MAX(o.created_at) AS ultimo_pedido
        FROM customers c
        LEFT JOIN orders o
               ON o.customer_id = c.id
              AND (o.payment_status = 'pagado' OR o.status IN ('pagado', 'procesando', 'completado'))
              AND o.status != 'cancelado'
        WHERE 1=1
    '''
    params = []

    if q:
        sql += " AND (c.nombre LIKE %s OR c.email LIKE %s OR c.telefono LIKE %s)"
        like_q = f"%{q}%"
        params.extend([like_q, like_q, like_q])

    if status_filter == 'activos':
        sql += " AND c.is_active = 1"
    elif status_filter == 'inactivos':
        sql += " AND c.is_active = 0"

    sql += " GROUP BY c.id"

    if order_by == 'nombre':
        sql += " ORDER BY c.nombre ASC"
    elif order_by == 'puntos':
        sql += " ORDER BY c.puntos DESC"
    elif order_by == 'gastado':
        sql += " ORDER BY total_gastado DESC"
    elif order_by == 'pedidos':
        sql += " ORDER BY total_pedidos DESC"
    else:
        sql += " ORDER BY c.created_at DESC"

    cur.execute(sql, params)
    customers = cur.fetchall()

    # Métricas Globales
    cur.execute('''
        SELECT COUNT(*) AS total_usuarios,
               SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END) AS activos,
               SUM(CASE WHEN is_active = 0 THEN 1 ELSE 0 END) AS inactivos,
               COALESCE(SUM(puntos), 0) AS puntos_totales
        FROM customers
    ''')
    kpi_stats = cur.fetchone() or {'total_usuarios': 0, 'activos': 0, 'inactivos': 0, 'puntos_totales': 0}

    cur.execute('''
        SELECT COALESCE(SUM(o.total), 0) AS facturacion_clientes
        FROM orders o
        WHERE o.customer_id IS NOT NULL
          AND (o.payment_status = 'pagado' OR o.status IN ('pagado', 'procesando', 'completado'))
          AND o.status != 'cancelado'
    ''')
    fact_row = cur.fetchone() or {'facturacion_clientes': 0}

    kpis = {
        'total_usuarios': int(kpi_stats.get('total_usuarios') or 0),
        'activos': int(kpi_stats.get('activos') or 0),
        'inactivos': int(kpi_stats.get('inactivos') or 0),
        'puntos_totales': int(kpi_stats.get('puntos_totales') or 0),
        'facturacion_clientes': int(fact_row.get('facturacion_clientes') or 0)
    }

    db.close()
    return render_template(
        'admin_usuarios.html',
        customers=customers,
        kpis=kpis,
        q=q,
        status_filter=status_filter,
        order_by=order_by
    )


@admin_bp.route('/admin/usuarios/sync-shopify-all', methods=['POST'])
@require_login
def admin_usuarios_sync_shopify_all():
    db = get_db()
    try:
        from ..shopify_api import sync_shopify_customers
        result = sync_shopify_customers(db=db)
        if result.get('ok'):
            imported = result.get('imported', 0)
            updated = result.get('updated', 0)
            total = result.get('total', 0)
            flash(
                f"Sincronización de clientes Shopify completada: {imported} nuevos, {updated} actualizados ({total} revisados).",
                'success'
            )
        else:
            flash(result.get('error') or 'Error al sincronizar clientes desde Shopify.', 'error')
    except Exception as e:
        flash(f'Error inesperado al sincronizar clientes de Shopify: {e}', 'error')
    finally:
        try:
            db.close()
        except Exception:
            pass
    return redirect(url_for('admin.admin_usuarios'))


@admin_bp.route('/admin/usuarios/crear', methods=['POST'])
@require_login
def admin_usuario_crear():
    nombre = (request.form.get('nombre') or '').strip()
    email = (request.form.get('email') or '').strip().lower()
    telefono = (request.form.get('telefono') or '').strip()
    password = (request.form.get('password') or '').strip()
    try:
        puntos = max(0, int(request.form.get('puntos', 100)))
    except (ValueError, TypeError):
        puntos = 100

    if not nombre or not email:
        flash('Nombre y correo electrónico son obligatorios.', 'error')
        return redirect(url_for('admin.admin_usuarios'))

    from werkzeug.security import generate_password_hash
    import secrets

    if not password:
        password = secrets.token_urlsafe(8)

    db = get_db()
    cur = db.cursor(dictionary=True)

    cur.execute('SELECT id FROM customers WHERE email = %s', [email])
    if cur.fetchone():
        flash(f"El correo '{email}' ya se encuentra registrado por otro usuario.", 'error')
        return redirect(url_for('admin.admin_usuarios'))

    cur.execute('''
        INSERT INTO customers (nombre, email, telefono, password_hash, puntos, is_active)
        VALUES (%s, %s, %s, %s, %s, 1)
    ''', [nombre, email, telefono, generate_password_hash(password), puntos])
    customer_id = cur.lastrowid

    if puntos > 0:
        cur.execute('''
            INSERT INTO customer_points_history (customer_id, puntos, motivo)
            VALUES (%s, %s, %s)
        ''', [customer_id, puntos, 'Bono inicial asignado por administración'])

    if hasattr(db, 'commit'):
        db.commit()

    # Sincronización con Shopify
    shopify_msg = ""
    try:
        from ..shopify_api import sync_customer_to_shopify
        ok_sh, sh_id, err_sh = sync_customer_to_shopify({
            'id': customer_id,
            'nombre': nombre,
            'email': email,
            'telefono': telefono
        }, db=db)
        if ok_sh:
            shopify_msg = " y sincronizado con Shopify exitosamente."
    except Exception as e:
        shopify_msg = f" (Aviso Shopify: {e})."

    flash(f"Usuario '{nombre}' creado exitosamente{shopify_msg}", 'success')
    return redirect(url_for('admin.admin_usuarios'))


@admin_bp.route('/admin/usuarios/<int:customer_id>/editar', methods=['POST'])
@require_login
def admin_usuario_editar(customer_id):
    nombre = (request.form.get('nombre') or '').strip()
    email = (request.form.get('email') or '').strip().lower()
    telefono = (request.form.get('telefono') or '').strip()
    password = (request.form.get('password') or '').strip()
    puntos_raw = request.form.get('puntos')

    if not nombre or not email:
        flash('Nombre y correo electrónico son obligatorios.', 'error')
        return redirect(url_for('admin.admin_usuarios'))

    db = get_db()
    cur = db.cursor(dictionary=True)

    cur.execute('SELECT * FROM customers WHERE id = %s', [customer_id])
    customer = cur.fetchone()
    if not customer:
        flash('Usuario no encontrado.', 'error')
        return redirect(url_for('admin.admin_usuarios'))

    cur.execute('SELECT id FROM customers WHERE email = %s AND id != %s', [email, customer_id])
    if cur.fetchone():
        flash(f"El correo '{email}' ya pertenece a otro usuario.", 'error')
        return redirect(url_for('admin.admin_usuarios'))

    updates = ['nombre = %s', 'email = %s', 'telefono = %s']
    params = [nombre, email, telefono]

    if password:
        from werkzeug.security import generate_password_hash
        updates.append('password_hash = %s')
        params.append(generate_password_hash(password))

    if puntos_raw is not None and puntos_raw != '':
        try:
            nuevos_puntos = max(0, int(puntos_raw))
            diff_puntos = nuevos_puntos - int(customer.get('puntos', 0))
            if diff_puntos != 0:
                updates.append('puntos = %s')
                params.append(nuevos_puntos)
                motivo_admin = f"Ajuste manual de administración ({'+' if diff_puntos > 0 else ''}{diff_puntos} pts)"
                cur.execute('''
                    INSERT INTO customer_points_history (customer_id, puntos, motivo)
                    VALUES (%s, %s, %s)
                ''', [customer_id, diff_puntos, motivo_admin])
        except (ValueError, TypeError):
            pass

    params.append(customer_id)
    cur.execute(f"UPDATE customers SET {', '.join(updates)} WHERE id = %s", params)

    if hasattr(db, 'commit'):
        db.commit()

    # Re-sincronizar Shopify
    try:
        from ..shopify_api import sync_customer_to_shopify
        sync_customer_to_shopify({
            'id': customer_id,
            'nombre': nombre,
            'email': email,
            'telefono': telefono
        }, db=db)
    except Exception:
        pass

    flash(f"Usuario '{nombre}' actualizado exitosamente.", 'success')
    return redirect(url_for('admin.admin_usuarios'))


@admin_bp.route('/admin/usuarios/<int:customer_id>/toggle', methods=['POST'])
@require_login
def admin_usuario_toggle(customer_id):
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('SELECT id, nombre, is_active FROM customers WHERE id = %s', [customer_id])
    customer = cur.fetchone()
    if not customer:
        flash('Usuario no encontrado.', 'error')
        return redirect(url_for('admin.admin_usuarios'))

    new_status = 0 if customer['is_active'] else 1
    cur.execute('UPDATE customers SET is_active = %s WHERE id = %s', [new_status, customer_id])
    if hasattr(db, 'commit'):
        db.commit()

    flash(f"Usuario '{customer['nombre']}' {'activado' if new_status else 'suspendido'}.", 'success')
    return redirect(url_for('admin.admin_usuarios'))


@admin_bp.route('/admin/usuarios/<int:customer_id>/eliminar', methods=['POST'])
@require_login
def admin_usuario_eliminar(customer_id):
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('SELECT id, nombre, email FROM customers WHERE id = %s', [customer_id])
    customer = cur.fetchone()
    if not customer:
        flash('Usuario no encontrado.', 'error')
        return redirect(url_for('admin.admin_usuarios'))

    try:
        from ..mailer import send_account_deleted_email
        send_account_deleted_email(customer['email'], customer['nombre'])
    except Exception:
        pass

    cur.execute('DELETE FROM customers WHERE id = %s', [customer_id])
    if hasattr(db, 'commit'):
        db.commit()

    flash(f"Usuario '{customer['nombre']}' eliminado permanentemente.", 'success')
    return redirect(url_for('admin.admin_usuarios'))


@admin_bp.route('/admin/usuarios/<int:customer_id>/detalle')
@require_login
def admin_usuario_detalle(customer_id):
    db = get_db()
    cur = db.cursor(dictionary=True)

    cur.execute('SELECT * FROM customers WHERE id = %s', [customer_id])
    customer = cur.fetchone()
    if not customer:
        return jsonify({'ok': False, 'error': 'Usuario no encontrado'}), 404

    # Compras / Pedidos del cliente
    cur.execute('''
        SELECT id, link_token, total, descuento, cupon_codigo, puntos_ganados, status, created_at, items_json
        FROM orders
        WHERE customer_id = %s
        ORDER BY created_at DESC
    ''', [customer_id])
    orders = cur.fetchall()

    for o in orders:
        if o.get('created_at'):
            o['fecha_fmt'] = o['created_at'].strftime('%d/%m/%Y %H:%M')
        if o.get('items_json'):
            try:
                parsed_items = json.loads(o['items_json'])
            except Exception:
                parsed_items = []
        else:
            parsed_items = []
        o['items'] = parsed_items
        o['items_list'] = parsed_items
        o['shopify_transactions'] = _parse_json_list(o.get('shopify_transactions_json'))
        o['shopify_events'] = _parse_json_list(o.get('shopify_events_json'))

    # Historial de Puntos
    cur.execute('''
        SELECT id, puntos, motivo, created_at
        FROM customer_points_history
        WHERE customer_id = %s
        ORDER BY created_at DESC
        LIMIT 50
    ''', [customer_id])
    points_history = cur.fetchall()
    for ph in points_history:
        if ph.get('created_at'):
            ph['fecha_fmt'] = ph['created_at'].strftime('%d/%m/%Y %H:%M')

    # Canjes de Premios
    cur.execute('''
        SELECT crr.*, r.nombre AS reward_nombre
        FROM customer_reward_redemptions crr
        JOIN rewards r ON r.id = crr.reward_id
        WHERE crr.customer_id = %s
        ORDER BY crr.created_at DESC
    ''', [customer_id])
    redemptions = cur.fetchall()
    for r in redemptions:
        if r.get('created_at'):
            r['fecha_fmt'] = r['created_at'].strftime('%d/%m/%Y %H:%M')

    session_data = {
        'canal': 'Tienda Web Oficial (siyash.cl)',
        'cookie_name': 'session (Flask Secure Cookie / HMAC SHA256)',
        'shopify_linked': bool(customer.get('shopify_customer_id')),
        'shopify_customer_id': customer.get('shopify_customer_id') or 'Pendiente de sincronizar',
        'auth_method': 'Email + Contraseña (PBKDF2 SHA256)',
        'fecha_registro': customer['created_at'].strftime('%d/%m/%Y %H:%M') if customer.get('created_at') else 'N/A'
    }

    return jsonify({
        'ok': True,
        'customer': {
            'id': customer['id'],
            'nombre': customer['nombre'],
            'email': customer['email'],
            'telefono': customer.get('telefono') or '',
            'puntos': customer.get('puntos', 0),
            'is_active': customer.get('is_active', 1),
            'shopify_customer_id': customer.get('shopify_customer_id') or '',
            'created_at': customer['created_at'].strftime('%d/%m/%Y %H:%M') if customer.get('created_at') else ''
        },
        'orders': orders,
        'points_history': points_history,
        'redemptions': redemptions,
        'session_data': session_data
    })


@admin_bp.route('/admin/usuarios/<int:customer_id>/sync-shopify', methods=['POST'])
@require_login
def admin_usuario_sync_shopify(customer_id):
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('SELECT * FROM customers WHERE id = %s', [customer_id])
    customer = cur.fetchone()
    if not customer:
        flash('Usuario no encontrado.', 'error')
        return redirect(url_for('admin.admin_usuarios'))

    try:
        from ..shopify_api import sync_customer_to_shopify
        ok, sh_id, err = sync_customer_to_shopify(customer, db=db)
        if ok:
            flash(f"Usuario '{customer['nombre']}' sincronizado con Shopify exitosamente (ID: {sh_id}).", 'success')
        else:
            flash(f"Error al sincronizar con Shopify: {err}", 'error')
    except Exception as e:
        flash(f"Excepción al conectar con Shopify: {e}", 'error')

    return redirect(url_for('admin.admin_usuarios'))


# -------------------------------------------------------------
# LOGÍSTICA, PICKING Y CONTROL DE DESPACHOS
# -------------------------------------------------------------

COURIER_TRACKING_URLS = {
    'Starken': 'https://www.starken.cl/seguimiento?codigo={tracking}',
    'Chilexpress': 'https://www.chilexpress.cl/seguimiento?orden={tracking}',
    'Blue Express': 'https://www.bluex.cl/seguimiento/?tracking={tracking}',
    'Correos de Chile': 'https://www.correos.cl/seguimiento-en-linea?envio={tracking}',
    'Delivery Propio': ''
}


ALLOWED_SYNC_REDIRECTS = {'/pedidos', '/admin/envios', '/admin/inventario'}


@admin_bp.route('/admin/sync-shopify-orders', methods=['POST'])
@require_login
def admin_sync_shopify_orders():
    next_page = (request.form.get('next') or '').strip()
    target_url = next_page if next_page in ALLOWED_SYNC_REDIRECTS else url_for('admin.admin_envios')
    try:
        from ..shopify_api import sync_shopify_paid_orders
        db = get_db()
        result = sync_shopify_paid_orders(db=db)
        if result.get('ok'):
            imported = result.get('imported', 0)
            existing = result.get('existing', 0)
            total = result.get('total', 0)
            flash(
                f"Sincronización de Shopify completada: {imported} pedido(s) pagado(s) nuevo(s) importado(s) ({existing} ya existían, {total} revisados).",
                'success'
            )
        else:
            flash(result.get('error') or 'Error al sincronizar pedidos pagados de Shopify.', 'error')
    except Exception as e:
        flash(f'Error inesperado al sincronizar pedidos pagados de Shopify: {e}', 'error')
    return redirect(target_url)


@admin_bp.route('/admin/envios')
@require_login
def admin_envios():
    db = get_db()
    cur = db.cursor(dictionary=True)

    stage_filter = (request.args.get('stage') or 'todos').strip().lower()
    q = (request.args.get('q') or '').strip()

    sql = '''
        SELECT o.*,
               COALESCE(c.nombre, o.nombre) AS cliente_nombre,
               COALESCE(c.email, o.email) AS cliente_email,
               COALESCE(c.telefono, o.telefono) AS cliente_telefono
        FROM orders o
        LEFT JOIN customers c ON c.id = o.customer_id
        WHERE (o.payment_status = 'pagado' OR o.status IN ('pagado', 'procesando', 'completado'))
          AND o.status != 'cancelado'
          AND (o.payment_status IS NULL OR o.payment_status != 'reembolsado')
    '''
    params = []

    if stage_filter == 'recibido':
        sql += " AND (o.dispatch_stage = 'recibido' OR o.dispatch_stage IS NULL OR o.dispatch_stage = '' OR o.dispatch_stage = 'pendiente_pago')"
    elif stage_filter in ('armado', 'empaquetado', 'despachado', 'entregado'):
        sql += " AND o.dispatch_stage = %s"
        params.append(stage_filter)

    if q:
        sql += " AND (o.id = %s OR o.nombre LIKE %s OR o.shipping_tracking LIKE %s OR o.barcode_val LIKE %s OR o.shopify_order_number LIKE %s)"
        try:
            q_id = int(q.replace('SIY-ORD-', '').replace('SIY-', '').replace('#', ''))
        except ValueError:
            q_id = -1
        like_q = f"%{q}%"
        params.extend([q_id, like_q, like_q, like_q, like_q])

    sql += " ORDER BY o.created_at DESC"

    cur.execute(sql, params)
    orders = cur.fetchall()

    for o in orders:
        if not o.get('barcode_val'):
            o['barcode_val'] = f"SIY-ORD-{o['id']:06d}"
        if not o.get('dispatch_stage') or o.get('dispatch_stage') == 'pendiente_pago':
            o['dispatch_stage'] = 'recibido'

        is_shopify = (
            o.get('payment_method') == 'shopify'
            or str(o.get('link_token') or '').startswith('SHOPIFY-')
        )
        o['is_shopify'] = is_shopify
        shopify_num = str(o.get('shopify_order_number') or '').strip()
        o['channel_label'] = f"Shopify {shopify_num}".strip() if is_shopify else 'WhatsApp'

        if o.get('items_json'):
            try:
                parsed_items = json.loads(o['items_json'])
            except Exception:
                parsed_items = []
        else:
            parsed_items = []
        o['items'] = parsed_items
        o['items_list'] = parsed_items
        o['shopify_transactions'] = _parse_json_list(o.get('shopify_transactions_json'))
        o['shopify_events'] = _parse_json_list(o.get('shopify_events_json'))

        courier = o.get('shipping_courier')
        tracking = o.get('shipping_tracking')
        if courier and tracking and courier in COURIER_TRACKING_URLS:
            tmpl = COURIER_TRACKING_URLS[courier]
            o['tracking_url'] = tmpl.format(tracking=tracking) if tmpl else ''
        else:
            o['tracking_url'] = ''

    cur.execute('''
        SELECT 
            SUM(CASE WHEN dispatch_stage = 'recibido' OR dispatch_stage IS NULL OR dispatch_stage = '' OR dispatch_stage = 'pendiente_pago' THEN 1 ELSE 0 END) AS c_recibido,
            SUM(CASE WHEN dispatch_stage = 'armado' THEN 1 ELSE 0 END) AS c_armado,
            SUM(CASE WHEN dispatch_stage = 'empaquetado' THEN 1 ELSE 0 END) AS c_empaquetado,
            SUM(CASE WHEN dispatch_stage = 'despachado' THEN 1 ELSE 0 END) AS c_despachado,
            SUM(CASE WHEN dispatch_stage = 'entregado' THEN 1 ELSE 0 END) AS c_entregado,
            COUNT(*) AS c_total
        FROM orders
        WHERE (payment_status = 'pagado' OR status IN ('pagado', 'procesando', 'completado'))
          AND status != 'cancelado'
          AND (payment_status IS NULL OR payment_status != 'reembolsado')
    ''')
    counts_row = cur.fetchone() or {}

    stage_counts = {
        'total': int(counts_row.get('c_total') or 0),
        'recibido': int(counts_row.get('c_recibido') or 0),
        'armado': int(counts_row.get('c_armado') or 0),
        'empaquetado': int(counts_row.get('c_empaquetado') or 0),
        'despachado': int(counts_row.get('c_despachado') or 0),
        'entregado': int(counts_row.get('c_entregado') or 0),
    }

    cur.execute('''
        SELECT COUNT(*) AS cnt
        FROM orders
        WHERE NOT (COALESCE(payment_method, '') = 'shopify' OR COALESCE(link_token, '') LIKE 'SHOPIFY-%')
          AND NOT (COALESCE(payment_status, '') = 'pagado' OR COALESCE(status, '') IN ('pagado', 'procesando', 'completado'))
          AND COALESCE(status, '') != 'cancelado'
    ''')
    pending_row = cur.fetchone() or {}
    pending_unpaid_count = int(pending_row.get('cnt') or 0)
    db.close()

    return render_template(
        'admin_envios.html',
        orders=orders,
        stage_counts=stage_counts,
        stage_filter=stage_filter,
        q=q,
        pending_unpaid_count=pending_unpaid_count
    )


@admin_bp.route('/admin/envios/<int:order_id>/etapa', methods=['POST'])
@require_login
def admin_envio_cambiar_etapa(order_id):
    db = get_db()
    cur = db.cursor(dictionary=True)

    cur.execute('''
        SELECT o.*, 
               COALESCE(c.nombre, o.nombre) AS cliente_nombre,
               COALESCE(c.email, o.email) AS cliente_email
        FROM orders o
        LEFT JOIN customers c ON c.id = o.customer_id
        WHERE o.id = %s
    ''', [order_id])
    order = cur.fetchone()

    if not order:
        flash('Pedido no encontrado.', 'error')
        return redirect(url_for('admin.admin_envios'))

    is_paid = (
        order.get('payment_status') == 'pagado'
        or order.get('status') in ('pagado', 'procesando', 'completado')
    )
    if not is_paid or order.get('status') == 'cancelado' or order.get('payment_status') == 'reembolsado':
        flash(f'No se puede avanzar despacho del pedido #{order_id}: el pago no está confirmado o el pedido fue cancelado/reembolsado.', 'error')
        return redirect(url_for('admin.admin_envios'))

    nueva_etapa = (request.form.get('nueva_etapa') or '').strip().lower()
    courier = (request.form.get('courier') or order.get('shipping_courier') or '').strip()
    tracking = (request.form.get('tracking') or order.get('shipping_tracking') or '').strip()
    direccion = (request.form.get('direccion') or order.get('shipping_address') or '').strip()
    comuna = (request.form.get('comuna') or order.get('shipping_commune') or '').strip()

    valid_stages = ('recibido', 'armado', 'empaquetado', 'despachado', 'entregado')
    if nueva_etapa not in valid_stages:
        flash('Etapa de despacho no válida.', 'error')
        return redirect(url_for('admin.admin_envios'))

    updates = [
        'dispatch_stage = %s',
        'shipping_courier = %s',
        'shipping_tracking = %s',
        'shipping_address = %s',
        'shipping_commune = %s'
    ]
    params = [nueva_etapa, courier or None, tracking or None, direccion or None, comuna or None]

    if nueva_etapa == 'entregado':
        updates.append("status = 'completado'")

    params.append(order_id)
    cur.execute(f"UPDATE orders SET {', '.join(updates)} WHERE id = %s", params)

    if hasattr(db, 'commit'):
        db.commit()

    recipient_email = order.get('cliente_email') or order.get('email')
    nombre_cliente = order.get('cliente_nombre') or order.get('nombre') or 'Cliente Siyash'

    if nueva_etapa == 'despachado' and recipient_email:
        tracking_url = ''
        if courier in COURIER_TRACKING_URLS and tracking:
            tmpl = COURIER_TRACKING_URLS[courier]
            tracking_url = tmpl.format(tracking=tracking) if tmpl else ''

        try:
            from ..mailer import send_order_shipped_email
            send_order_shipped_email(recipient_email, {
                'id': order_id,
                'nombre': nombre_cliente,
                'courier': courier or 'Courier Express',
                'tracking_number': tracking or 'En asignación',
                'tracking_url': tracking_url,
                'direccion_envio': f"{direccion}, {comuna}".strip(', ') if direccion else 'Domicilio del cliente'
            })
            flash(f"Pedido #{order_id} marcado como 'Despachado' y correo de seguimiento enviado a {recipient_email}.", 'success')
        except Exception as e:
            flash(f"Pedido #{order_id} despachado. Aviso de correo: {e}", 'warning')

    elif nueva_etapa == 'entregado' and recipient_email:
        try:
            from ..mailer import send_order_delivered_email
            send_order_delivered_email(recipient_email, {
                'id': order_id,
                'nombre': nombre_cliente,
                'fecha_entrega': datetime.now().strftime('%d/%m/%Y %H:%M')
            })
            flash(f"Pedido #{order_id} marcado como 'Entregado' y correo de confirmación enviado a {recipient_email}.", 'success')
        except Exception as e:
            flash(f"Pedido #{order_id} entregado. Aviso de correo: {e}", 'warning')
    else:
        flash(f"Pedido #{order_id} actualizado a etapa '{nueva_etapa.capitalize()}'.", 'success')

    return redirect(url_for('admin.admin_envios', stage=nueva_etapa))


@admin_bp.route('/admin/envios/<int:order_id>/subir-foto', methods=['POST'])
@require_login
def admin_envio_subir_foto(order_id):
    if 'foto' not in request.files:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
            return jsonify({'ok': False, 'error': 'No se adjuntó archivo de fotografía.'}), 400
        flash('No se seleccionó ningún archivo de fotografía.', 'error')
        return redirect(url_for('admin.admin_envios'))

    file = request.files['foto']
    if not file or not file.filename:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
            return jsonify({'ok': False, 'error': 'Archivo de fotografía vacío.'}), 400
        flash('Archivo de fotografía vacío.', 'error')
        return redirect(url_for('admin.admin_envios'))

    import secrets
    upload_dir = os.path.join(os.path.dirname(__file__), '..', '..', 'static', 'uploads', 'despachos')
    os.makedirs(upload_dir, exist_ok=True)

    ext = os.path.splitext(file.filename)[1].lower() or '.jpg'
    filename = f"orden_{order_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}{ext}"
    dest_path = os.path.join(upload_dir, filename)
    file.save(dest_path)

    relative_url = f"/static/uploads/despachos/{filename}"

    db = get_db()
    cur = db.cursor()
    cur.execute('''
        UPDATE orders 
        SET package_photo = %s,
            dispatch_stage = CASE 
                WHEN dispatch_stage IN ('recibido', 'armado') THEN 'empaquetado' 
                ELSE dispatch_stage 
            END
        WHERE id = %s
    ''', [relative_url, order_id])

    if hasattr(db, 'commit'):
        db.commit()

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({'ok': True, 'photo_url': relative_url, 'message': 'Fotografía validada exitosamente.'})

    flash(f"Fotografía de validación guardada exitosamente para el Pedido #{order_id}.", 'success')
    return redirect(url_for('admin.admin_envios'))


@admin_bp.route('/admin/envios/<int:order_id>/etiqueta')
@require_login
def admin_envio_etiqueta(order_id):
    db = get_db()
    cur = db.cursor(dictionary=True)

    cur.execute('''
        SELECT o.*,
               COALESCE(c.nombre, o.nombre) AS cliente_nombre,
               COALESCE(c.telefono, o.telefono) AS cliente_telefono,
               COALESCE(c.email, o.email) AS cliente_email
        FROM orders o
        LEFT JOIN customers c ON c.id = o.customer_id
        WHERE o.id = %s
    ''', [order_id])
    order = cur.fetchone()

    if not order:
        return "Pedido no encontrado", 404

    if not order.get('barcode_val'):
        order['barcode_val'] = f"SIY-ORD-{order['id']:06d}"

    if order.get('items_json'):
        try:
            parsed_items = json.loads(order['items_json'])
        except Exception:
            parsed_items = []
    else:
        parsed_items = []
    order['items'] = parsed_items
    order['items_list'] = parsed_items

    return render_template('admin_etiqueta_despacho.html', order=order)


@admin_bp.route('/api/envios/scan/<path:barcode_query>')
@require_login
def api_envios_scan(barcode_query):
    raw = barcode_query.strip().upper()
    order_id = None

    if raw.startswith('SIY-ORD-'):
        try:
            order_id = int(raw.replace('SIY-ORD-', ''))
        except ValueError:
            pass
    elif raw.startswith('SIY-'):
        try:
            order_id = int(raw.replace('SIY-', ''))
        except ValueError:
            pass
    else:
        try:
            order_id = int(raw)
        except ValueError:
            pass

    db = get_db()
    cur = db.cursor(dictionary=True)

    if order_id:
        cur.execute('SELECT * FROM orders WHERE id = %s', [order_id])
    else:
        cur.execute('SELECT * FROM orders WHERE shipping_tracking = %s OR barcode_val = %s', [raw, raw])

    order = cur.fetchone()
    if not order:
        return jsonify({'ok': False, 'error': f"No se encontró ningún pedido para el código '{raw}'"}), 404

    return jsonify({
        'ok': True,
        'order': {
            'id': order['id'],
            'nombre': order['nombre'],
            'telefono': order.get('telefono'),
            'total': order['total'],
            'dispatch_stage': order.get('dispatch_stage') or 'recibido',
            'package_photo': order.get('package_photo'),
            'courier': order.get('shipping_courier'),
            'tracking': order.get('shipping_tracking'),
            'barcode': order.get('barcode_val') or f"SIY-ORD-{order['id']:06d}"
        }
    })


_ADMIN_EMAIL_RE = __import__('re').compile(r'^[^\s@<>()]+@[^\s@<>()]+\.[^\s@<>()]{2,}$')


def _extract_comunicado_payload():
    data = request.get_json(silent=True) if request.is_json else request.form
    data = data or {}
    return {
        'titulo': (data.get('titulo') or '').strip(),
        'badge': (data.get('badge') or 'COMUNICADO OFICIAL').strip().upper(),
        'subtitulo': (data.get('subtitulo') or '').strip(),
        'mensaje': (data.get('mensaje') or '').strip(),
        'cta_texto': (data.get('cta_texto') or 'VER NOVEDADES').strip(),
        'cta_url': (data.get('cta_url') or 'https://siyash.cl/perfumes').strip(),
        'segmento': (data.get('segmento') or 'todos').strip(),
        'email_prueba': (data.get('email_prueba') or '').strip(),
    }


def _fetch_active_coupons(cur):
    """Return active, non-expired, non-exhausted coupons for admin marketing/comunicados studios."""
    try:
        cur.execute('''
            SELECT id, codigo, tipo, valor, minimo_compra, limite_usos, usos_actuales,
                   valido_hasta,
                   COALESCE(es_privado, 0) AS es_privado,
                   COALESCE(solo_registrados, 0) AS solo_registrados
            FROM coupons
            WHERE is_active = 1
              AND (valido_hasta IS NULL OR valido_hasta >= NOW())
              AND (limite_usos IS NULL OR usos_actuales < limite_usos)
            ORDER BY created_at DESC
        ''')
        rows = cur.fetchall() or []
    except Exception:
        return []

    out = []
    for r in rows:
        vh = r.get('valido_hasta')
        vh_fmt = vh.strftime('%d/%m/%Y') if hasattr(vh, 'strftime') else (str(vh)[:10] if vh else '')
        out.append({
            'id': int(r['id']),
            'codigo': str(r.get('codigo') or '').strip().upper(),
            'tipo': str(r.get('tipo') or 'porcentaje').strip().lower(),
            'valor': int(r.get('valor') or 0),
            'minimo_compra': int(r.get('minimo_compra') or 0),
            'es_privado': int(r.get('es_privado') or 0),
            'solo_registrados': int(r.get('solo_registrados') or 0),
            'valido_hasta_fmt': vh_fmt,
        })
    return out


@admin_bp.route('/admin/comunicados', methods=['GET'])
@require_login
def admin_comunicados():
    from ..mailer import get_smtp_status
    from ..instagram_api import get_instagram_status
    db = get_db()
    cur = None
    try:
        cur = db.cursor(dictionary=True)

        # Contadores de audiencia para segmentación
        cur.execute("SELECT COUNT(*) as total FROM customers WHERE is_active = 1")
        r_total = cur.fetchone()
        total_customers = r_total['total'] if r_total else 0

        cur.execute("SELECT COUNT(*) as total FROM customers WHERE is_active = 1 AND puntos >= 100")
        r_club = cur.fetchone()
        total_club = r_club['total'] if r_club else 0

        cur.execute("SELECT COUNT(DISTINCT c.id) as total FROM customers c JOIN orders o ON o.customer_id = c.id WHERE c.is_active = 1")
        r_comp = cur.fetchone()
        total_compradores = r_comp['total'] if r_comp else 0

        # Historial de comunicados
        cur.execute("SELECT * FROM announcements ORDER BY created_at DESC LIMIT 20")
        announcements = cur.fetchall()

        coupons = _fetch_active_coupons(cur)
        smtp_status = get_smtp_status(db=db)
        ig_status = get_instagram_status(db=db)
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        db.close()

    return render_template(
        'admin_comunicados.html',
        total_customers=total_customers,
        total_club=total_club,
        total_compradores=total_compradores,
        announcements=announcements,
        coupons=coupons,
        smtp_status=smtp_status,
        ig_status=ig_status,
    )


@admin_bp.route('/admin/comunicados/prueba', methods=['POST'])
@require_login
def admin_comunicados_prueba():
    from ..mailer import send_announcement_email_detailed, get_smtp_status

    payload = _extract_comunicado_payload()
    titulo = payload['titulo']
    mensaje = payload['mensaje']
    email_prueba = payload['email_prueba']

    if not email_prueba or not _ADMIN_EMAIL_RE.match(email_prueba):
        return jsonify({
            'ok': False,
            'code': 'invalid_recipient',
            'message': 'Ingresa un correo electrónico válido para enviar la prueba.',
        }), 400

    if not titulo or not mensaje:
        return jsonify({
            'ok': False,
            'code': 'missing_fields',
            'message': 'Debes completar el título y el mensaje del comunicado antes de enviar una prueba.',
        }), 400

    db = get_db()
    try:
        smtp_status = get_smtp_status(db=db)
        subject_preview = f"[PRUEBA] {titulo} | Siyash"
        ok, detail, code = send_announcement_email_detailed(email_prueba, {
            'titulo': f"[PRUEBA] {titulo}",
            'tag': payload['badge'],
            'subtitulo': payload['subtitulo'],
            'nombre': 'Administrador Siyash',
            'cuerpo': mensaje,
            'cta_texto': payload['cta_texto'],
            'cta_url': payload['cta_url'],
        }, db=db)
    finally:
        db.close()

    try:
        from ..audit import log_event
        log_event(
            category='admin',
            action='comunicado.test_email',
            details=f"Prueba a {email_prueba} ({code}): {detail}",
            severity='info' if ok else 'warning',
            actor_type='admin',
            actor_id=session.get('user_id'),
            actor_name=session.get('username'),
            target=email_prueba,
        )
    except Exception:
        pass

    return jsonify({
        'ok': ok,
        'code': code,
        'message': detail,
        'recipient': email_prueba,
        'subject': subject_preview,
        'smtp_host': smtp_status.get('host') or '',
        'smtp_configured': smtp_status.get('configured', False),
    }), (200 if ok else 502)


@admin_bp.route('/admin/comunicados/preview', methods=['POST'])
@require_login
def admin_comunicados_preview():
    from ..mailer import render_announcement_html

    payload = _extract_comunicado_payload()
    titulo = payload['titulo'] or 'Comunicado Oficial'
    html = render_announcement_html({
        'titulo': f"[PRUEBA] {titulo}",
        'tag': payload['badge'],
        'subtitulo': payload['subtitulo'],
        'nombre': 'Administrador Siyash',
        'cuerpo': payload['mensaje'],
        'cta_texto': payload['cta_texto'],
        'cta_url': payload['cta_url'],
    })
    return jsonify({
        'ok': True,
        'subject': f"[PRUEBA] {titulo} | Siyash",
        'html': html,
    })


@admin_bp.route('/admin/comunicados/smtp', methods=['POST'])
@require_login
def admin_comunicados_smtp():
    from ..mailer import get_smtp_status, clear_smtp_detect_cache
    from .store import clear_settings_cache

    data = request.get_json(silent=True) if request.is_json else request.form
    data = data or {}

    smtp_host = (data.get('smtp_host') or '').strip()
    smtp_user = (data.get('smtp_user') or '').strip()
    smtp_password = data.get('smtp_password') or ''
    smtp_from = (data.get('smtp_from') or '').strip()
    default_port = '25' if not smtp_user else '587'
    smtp_port_raw = str(data.get('smtp_port') or default_port).strip()
    default_sec = 'none' if smtp_port_raw == '25' else 'tls'
    smtp_secure = (data.get('smtp_secure') or default_sec).strip().lower()

    if not smtp_host:
        return jsonify({
            'ok': False,
            'message': 'Debes ingresar el servidor Postfix/SMTP (ej: IP del servidor en puerto 25 o smtp.gmail.com).',
        }), 400

    if any('\r' in v or '\n' in v for v in (smtp_host, smtp_user, smtp_from)) or any(c.isspace() for c in smtp_host):
        return jsonify({
            'ok': False,
            'message': 'Los campos SMTP/Postfix no pueden contener saltos de línea ni espacios inválidos en el servidor.',
        }), 400

    try:
        smtp_port = int(smtp_port_raw)
        if not (1 <= smtp_port <= 65535):
            raise ValueError()
    except (TypeError, ValueError):
        return jsonify({
            'ok': False,
            'message': 'El puerto debe ser un número válido entre 1 y 65535 (ej: 25 para Postfix, 587 o 465 para SMTP).',
        }), 400

    if smtp_secure not in ('tls', 'ssl', 'none'):
        smtp_secure = default_sec

    if not smtp_from:
        smtp_from = f"Siyash Perfumería <{smtp_user}>" if '@' in smtp_user else 'Siyash Perfumería <contacto@siyash.cl>'

    db = get_db()
    try:
        set_setting(db, 'smtp_host', smtp_host)
        set_setting(db, 'smtp_port', str(smtp_port))
        set_setting(db, 'smtp_user', smtp_user)
        set_setting(db, 'smtp_from', smtp_from)
        set_setting(db, 'smtp_secure', smtp_secure)
        if not smtp_user:
            # Postfix / unauthenticated relay mode: clear stored SMTP password
            set_setting(db, 'smtp_password', '')
        elif smtp_password:
            set_setting(db, 'smtp_password', smtp_password)
        clear_settings_cache()
        clear_smtp_detect_cache()
        status = get_smtp_status(db=db)
    finally:
        db.close()

    try:
        from ..audit import log_event
        mode_desc = 'Postfix sin auth' if not smtp_user else f'SMTP usuario={smtp_user}'
        log_event(
            category='admin',
            action='smtp.config_updated',
            details=f"Correo saliente actualizado: {smtp_host}:{smtp_port} ({smtp_secure.upper()}) {mode_desc}",
            severity='info',
            actor_type='admin',
            actor_id=session.get('user_id'),
            actor_name=session.get('username'),
            target='settings:smtp',
        )
    except Exception:
        pass

    if status['configured']:
        mode_label = 'Postfix / Relay' if status.get('mode') == 'postfix' else 'SMTP'
        msg = f"Configuración {mode_label} guardada ({smtp_host}:{smtp_port}). Ya podés enviar un correo de prueba."
    else:
        msg = "Configuración guardada, pero ingresaste usuario SMTP sin contraseña. Ingresa la contraseña o deja el usuario vacío para Postfix sin autenticación."
    return jsonify({'ok': True, 'message': msg, 'smtp_status': status})


@admin_bp.route('/admin/comunicados/enviar', methods=['POST'])
@require_login
def admin_comunicados_enviar():
    from ..mailer import send_announcement_email_detailed, get_smtp_status

    payload = _extract_comunicado_payload()
    titulo = payload['titulo']
    badge = payload['badge']
    subtitulo = payload['subtitulo']
    mensaje = payload['mensaje']
    cta_texto = payload['cta_texto']
    cta_url = payload['cta_url']
    segmento = payload['segmento']
    es_prueba = request.form.get('es_prueba') == '1'
    email_prueba = payload['email_prueba']

    if not titulo or not mensaje:
        flash('Debes completar el título y el mensaje del comunicado.', 'error')
        return redirect(url_for('admin.admin_comunicados'))

    db = get_db()
    cur = None
    try:
        # Si es envío de prueba a un email puntual (fallback no-AJAX)
        if es_prueba:
            if not email_prueba or not _ADMIN_EMAIL_RE.match(email_prueba):
                flash('Ingresa un correo válido para el envío de prueba.', 'error')
                return redirect(url_for('admin.admin_comunicados'))

            ok, detail, _code = send_announcement_email_detailed(email_prueba, {
                'titulo': f"[PRUEBA] {titulo}",
                'tag': badge,
                'subtitulo': subtitulo,
                'nombre': 'Administrador Siyash',
                'cuerpo': mensaje,
                'cta_texto': cta_texto,
                'cta_url': cta_url,
            }, db=db)
            flash(detail, 'success' if ok else 'error')
            return redirect(url_for('admin.admin_comunicados'))

        # Verificar que SMTP esté configurado antes de difundir masivamente
        smtp_status = get_smtp_status(db=db)
        if not smtp_status['configured']:
            flash(
                f"No se puede difundir el comunicado porque el servidor de correo no está configurado "
                f"(faltan: {', '.join(smtp_status['missing'])}). Configúralo arriba en 'Configurar Correo'.",
                'error',
            )
            return redirect(url_for('admin.admin_comunicados'))

        cur = db.cursor(dictionary=True)

        # Envío a segmento real
        if segmento == 'club':
            cur.execute("SELECT id, email, nombre FROM customers WHERE is_active = 1 AND puntos >= 100")
        elif segmento == 'compras':
            cur.execute("SELECT DISTINCT c.id, c.email, c.nombre FROM customers c JOIN orders o ON o.customer_id = c.id WHERE c.is_active = 1")
        else:
            cur.execute("SELECT id, email, nombre FROM customers WHERE is_active = 1")

        recipients = cur.fetchall()
        total_dest = len(recipients)
        enviados_ok = 0
        fallidos = 0
        last_error = ''

        for r in recipients:
            if not r.get('email'):
                continue
            ok, detail, _code = send_announcement_email_detailed(r['email'], {
                'titulo': titulo,
                'tag': badge,
                'subtitulo': subtitulo,
                'nombre': r.get('nombre') or 'Cliente Siyash',
                'cuerpo': mensaje,
                'cta_texto': cta_texto,
                'cta_url': cta_url,
            }, db=db)
            if ok:
                enviados_ok += 1
            else:
                fallidos += 1
                last_error = detail

        # Registrar en histórico
        cur.execute("""
            INSERT INTO announcements (titulo, badge, subtitulo, mensaje, cta_text, cta_url, segmento, total_destinatarios, enviados_ok)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, [titulo, badge, subtitulo, mensaje, cta_texto, cta_url, segmento, total_dest, enviados_ok])
        db.commit()

        if total_dest == 0:
            flash(f"Comunicado '{titulo}' guardado, pero no había destinatarios en el segmento seleccionado.", 'error')
        elif enviados_ok == 0:
            flash(f"No se pudo enviar el comunicado '{titulo}' (0/{total_dest} entregados). Último error: {last_error}", 'error')
        elif fallidos > 0:
            flash(f"Comunicado '{titulo}' enviado a {enviados_ok}/{total_dest} destinatarios ({fallidos} fallaron: {last_error}).", 'error')
        else:
            flash(f"Comunicado '{titulo}' emitido exitosamente a {enviados_ok} destinatarios.", 'success')
        return redirect(url_for('admin.admin_comunicados'))
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        db.close()


# ============================================================================
# MARKETING & INSTAGRAM SOCIAL STUDIO
# ============================================================================

def _fmt_clp(val):
    try:
        n = int(round(float(val or 0)))
    except (TypeError, ValueError):
        n = 0
    return f"${n:,}".replace(',', '.')


def _apply_coupon_discount(price, coupon):
    if not coupon or not price or price <= 0:
        return price, 0
    tipo = (coupon.get('tipo') or '').lower()
    valor = int(coupon.get('valor') or 0)
    if tipo == 'porcentaje' and valor > 0:
        disc = int(round(price * (valor / 100.0)))
    elif tipo == 'monto_fijo' and valor > 0:
        disc = min(price, valor)
    else:
        disc = 0
    disc = max(0, min(price, disc))
    return max(0, price - disc), disc


def _generate_instagram_caption(p, handle="siyash.cl", compare_price=False, old_price=None, current_price=None, coupon=None):
    """Genera la descripción profesional para Instagram con pirámide olfativa, comparativa de precio y cupón."""
    nombre = p.get('nombre') or 'Fragancia Exclusiva'
    linea = p.get('linea') or 'Siyash Perfumería'
    formato = p.get('formato') or '100 ml'
    genero = (p.get('genero') or '').strip().lower()
    precio_actual = int(current_price) if (current_price and int(current_price) > 0) else int(p.get('precio_venta') or 0)
    precio_sin_desc = int(old_price or p.get('precio_original') or 0)

    # Parsing notas olfativas
    aromas_raw = p.get('aromas')
    notas = {'salida': [], 'corazon': [], 'fondo': []}
    if aromas_raw:
        try:
            parsed = json.loads(aromas_raw) if isinstance(aromas_raw, str) else aromas_raw
            if isinstance(parsed, dict):
                for k in ('salida', 'corazon', 'fondo'):
                    val = parsed.get(k)
                    if isinstance(val, list):
                        notas[k] = [str(x).capitalize() for x in val if x]
                    elif isinstance(val, str) and val.strip():
                        notas[k] = [str(x).strip().capitalize() for x in val.split(',') if x.strip()]
        except Exception:
            pass

    salida_txt = ", ".join(notas['salida']) if notas['salida'] else "Cítricos luminosos y acordes frescos vibrantes"
    corazon_txt = ", ".join(notas['corazon']) if notas['corazon'] else "Especias finas, florales selectos y maderas nobles"
    fondo_txt = ", ".join(notas['fondo']) if notas['fondo'] else "Ámbar cálido, vainilla suave y notas almizcladas"

    genero_adj = "masculina" if "hombre" in genero else ("femenina" if "mujer" in genero else "unisex")
    fam = p.get('aroma_family') or 'Oriental Especiada'

    clean_linea = "".join(ch for ch in linea if ch.isalnum())
    clean_nombre = "".join(ch for ch in nombre.split()[0:3] if ch.isalnum())

    handle_clean = handle.replace('@', '').strip() or 'siyash.cl'

    price_lines = []
    has_compare = bool(compare_price and precio_sin_desc > precio_actual > 0)
    if has_compare:
        ahorro = precio_sin_desc - precio_actual
        pct_off = int(round((ahorro / precio_sin_desc) * 100))
        price_lines.append(f"🏷️ Antes: {_fmt_clp(precio_sin_desc)} → Ahora: {_fmt_clp(precio_actual)} (-{pct_off}%)")
    elif precio_actual > 0:
        price_lines.append(f"💰 Precio: {_fmt_clp(precio_actual)}")
    else:
        price_lines.append("💰 Precio: Consultar precio")

    if coupon and coupon.get('codigo'):
        c_code = coupon['codigo']
        c_label = f"{coupon['valor']}% OFF" if coupon.get('tipo') == 'porcentaje' else f"{_fmt_clp(coupon.get('valor'))} OFF"
        final_with_coupon, disc_amt = _apply_coupon_discount(precio_actual, coupon)
        if precio_actual > 0 and disc_amt > 0:
            price_lines.append(f"🎟️ Con código {c_code} ({c_label}): {_fmt_clp(final_with_coupon)}")
        else:
            price_lines.append(f"🎟️ Código de descuento: {c_code} ({c_label})")
        if coupon.get('minimo_compra') and int(coupon['minimo_compra']) > 0:
            price_lines.append(f"   (Válido en compras desde {_fmt_clp(coupon['minimo_compra'])})")

    price_block = "\n".join(price_lines)

    caption = (
        f"Una fragancia {genero_adj} envolvente, magnética y sofisticada que destaca en cualquier ocasión. "
        f"✨ Elegante, memorable y perfecta para quienes buscan proyectar carácter y dejar huella.\n\n"
        f"🍒 Notas de salida: {salida_txt}.\n"
        f"💜 Notas de corazón: {corazon_txt}.\n"
        f"🌰 Notas de fondo: {fondo_txt}.\n\n"
        f"✨ Familia olfativa {fam}: una composición de alta fijación y proyección impecable.\n\n"
        f"{price_block}\n"
        f"🧴 Formato: {formato}\n"
        f"📦 Envíos rápidos a todo Chile 🇨🇱\n"
        f"🔒 100% Original Garantizado\n\n"
        f"👑 Disponible en @{handle_clean} (Link directo en nuestra biografía)\n\n"
        f"#{clean_linea} #{clean_nombre} #SiyashPerfumeria #PerfumesChile #Perfumeria #PerfumesOriginales #FraganciasChile"
    )
    return caption


def _prepare_marketing_product_dict(p, prefer_navidad=False):
    from .store import _apply_product_promo
    item = dict(p)
    base_price = int(item.get('precio_venta') or 0)
    _apply_product_promo(item, prefer_navidad=prefer_navidad)
    precio_actual = int(item.get('precio_venta') or base_price)
    precio_original = int(item.get('precio_original') or base_price)
    retail_ref = int(item.get('precio_retail_ref') or 0)
    if retail_ref <= precio_actual:
        retail_ref = 0
    item['precio_venta'] = precio_actual
    item['precio_original'] = precio_original
    item['precio_base'] = base_price
    item['precio_retail_ref'] = retail_ref
    item['promo_pct'] = int(item.get('promo_pct') or 0)
    item['promo_type'] = item.get('promo_type') or ''
    return item


@admin_bp.route('/admin/marketing', methods=['GET'])
@require_login
def admin_marketing():
    """Estudio de Marketing y Generador de Piezas para Instagram (Post & Stories)."""
    from .store import _is_navidad_mode_active
    from ..instagram_api import get_instagram_status
    prefer_navidad = _is_navidad_mode_active()
    db = get_db()
    cur = None
    try:
        cur = db.cursor(dictionary=True)
        cur.execute('''
            SELECT p.sku, p.nombre, p.linea, p.genero, p.formato, p.precio_venta,
                   p.imagen, p.aromas, p.aroma_family, p.stock,
                   COALESCE(p.popularity_score, 0) AS popularity_score,
                   COALESCE(p.en_cyber, 0) AS en_cyber,
                   COALESCE(p.descuento_cyber_pct, 0) AS descuento_cyber_pct,
                   COALESCE(p.en_navidad, 0) AS en_navidad,
                   COALESCE(p.descuento_navidad_pct, 0) AS descuento_navidad_pct,
                   COALESCE(NULLIF(cp.precio_retail, 0), NULLIF(mp.precio_retail, 0), NULLIF(sp.precio_retail, 0), 0) AS precio_retail_ref
            FROM products p
            LEFT JOIN cosmetic_products cp ON cp.sku = p.sku
            LEFT JOIN multimarca_matches mmk ON mmk.sku_wholesale = p.sku
            LEFT JOIN multimarca_products mp ON mp.sku = mmk.sku_mm
            LEFT JOIN silk_matches smk ON smk.sku_wholesale = p.sku
            LEFT JOIN silk_products sp ON sp.sku = smk.sku_silk
            WHERE p.is_active = 1 AND p.stock > 0
            ORDER BY (p.imagen IS NOT NULL AND p.imagen != '') DESC, p.popularity_score DESC, p.nombre ASC
            LIMIT 200
        ''')
        raw_products = cur.fetchall() or []
        products = [_prepare_marketing_product_dict(p, prefer_navidad=prefer_navidad) for p in raw_products]
        coupons = _fetch_active_coupons(cur)
        ig_status = get_instagram_status(db=db)
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        db.close()

    # Preseleccionar el primer producto con foto para inicializar el estudio
    first_product = next((p for p in products if p.get('imagen')), (products[0] if products else None))
    initial_caption = _generate_instagram_caption(first_product) if first_product else ""

    return render_template(
        'admin_marketing.html',
        products=products,
        first_product=first_product,
        coupons=coupons,
        ig_status=ig_status,
        initial_caption=initial_caption,
    )


@admin_bp.route('/api/marketing/product/<sku>', methods=['GET'])
@require_login
def api_marketing_product(sku):
    """Devuelve los datos completos del perfume y genera su copy dinámico."""
    from .store import _is_navidad_mode_active
    prefer_navidad = _is_navidad_mode_active()
    coupon_code = (request.args.get('coupon') or '').strip().upper()
    compare_price = request.args.get('compare') == '1'
    try:
        old_price_param = int(request.args.get('old_price') or 0)
    except (TypeError, ValueError):
        old_price_param = 0
    try:
        current_price_param = int(request.args.get('current_price') or 0)
    except (TypeError, ValueError):
        current_price_param = 0

    db = get_db()
    cur = None
    try:
        cur = db.cursor(dictionary=True)
        cur.execute('''
            SELECT p.sku, p.nombre, p.linea, p.genero, p.formato, p.precio_venta,
                   p.imagen, p.aromas, p.aroma_family, p.stock,
                   COALESCE(p.en_cyber, 0) AS en_cyber,
                   COALESCE(p.descuento_cyber_pct, 0) AS descuento_cyber_pct,
                   COALESCE(p.en_navidad, 0) AS en_navidad,
                   COALESCE(p.descuento_navidad_pct, 0) AS descuento_navidad_pct,
                   COALESCE(NULLIF(cp.precio_retail, 0), NULLIF(mp.precio_retail, 0), NULLIF(sp.precio_retail, 0), 0) AS precio_retail_ref
            FROM products p
            LEFT JOIN cosmetic_products cp ON cp.sku = p.sku
            LEFT JOIN multimarca_matches mmk ON mmk.sku_wholesale = p.sku
            LEFT JOIN multimarca_products mp ON mp.sku = mmk.sku_mm
            LEFT JOIN silk_matches smk ON smk.sku_wholesale = p.sku
            LEFT JOIN silk_products sp ON sp.sku = smk.sku_silk
            WHERE p.sku = %s
            LIMIT 1
        ''', [sku])
        raw_product = cur.fetchone()
        coupon_obj = None
        if coupon_code:
            active_coupons = _fetch_active_coupons(cur)
            coupon_obj = next((c for c in active_coupons if c['codigo'] == coupon_code), None)
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        db.close()

    if not raw_product:
        return jsonify({'ok': False, 'error': 'Producto no encontrado'}), 404

    product = _prepare_marketing_product_dict(raw_product, prefer_navidad=prefer_navidad)
    handle = request.args.get('handle', 'siyash.cl')
    caption = _generate_instagram_caption(
        product,
        handle=handle,
        compare_price=compare_price,
        old_price=old_price_param or None,
        current_price=(current_price_param if (compare_price and current_price_param > 0) else None),
        coupon=coupon_obj,
    )

    # Parsing notas para retorno estructurado
    notas = {'salida': [], 'corazon': [], 'fondo': []}
    if product.get('aromas'):
        try:
            parsed = json.loads(product['aromas']) if isinstance(product['aromas'], str) else product['aromas']
            if isinstance(parsed, dict):
                for k in ('salida', 'corazon', 'fondo'):
                    val = parsed.get(k)
                    if isinstance(val, list):
                        notas[k] = val
                    elif isinstance(val, str):
                        notas[k] = [x.strip() for x in val.split(',') if x.strip()]
        except Exception:
            pass

    return jsonify({
        'ok': True,
        'product': {
            'sku': product['sku'],
            'nombre': product['nombre'],
            'linea': product['linea'],
            'genero': product['genero'],
            'formato': product['formato'] or '100 ml',
            'precio_venta': product['precio_venta'],
            'precio_original': product['precio_original'],
            'precio_base': product['precio_base'],
            'precio_retail_ref': product['precio_retail_ref'],
            'promo_pct': product['promo_pct'],
            'promo_type': product['promo_type'],
            'precio_fmt': _fmt_clp(product['precio_venta']) if product['precio_venta'] else '$0',
            'imagen': product['imagen'],
            'aroma_family': product['aroma_family'] or 'Oriental',
            'notas': notas,
        },
        'caption': caption,
    })


@admin_bp.route('/admin/marketing/instagram-config', methods=['POST'])
@require_login
def admin_instagram_config():
    """Guarda y verifica el Access Token oficial de Meta / Instagram Graph API."""
    from ..instagram_api import (
        get_instagram_config,
        get_instagram_status,
        verify_and_discover_account,
    )
    from .store import clear_settings_cache

    data = request.get_json(silent=True) if request.is_json else request.form
    data = data or {}
    action = (data.get('action') or 'save').strip().lower()

    db = get_db()
    try:
        if action == 'disconnect':
            set_setting(db, 'ig_access_token', '')
            set_setting(db, 'ig_account_id', '')
            set_setting(db, 'ig_username', '')
            set_setting(db, 'ig_api_mode', 'auto')
            clear_settings_cache()
            status = get_instagram_status(db=db)
            return jsonify({
                'ok': True,
                'message': 'Conexión con Instagram API desconectada.',
                'ig_status': status,
            })

        existing = get_instagram_config(db=db)
        access_token = (data.get('access_token') or '').strip() or existing.get('access_token', '')
        account_id = (data.get('account_id') or '').strip()
        api_mode = (data.get('api_mode') or 'auto').strip().lower()
        if api_mode not in ('auto', 'instagram_login', 'facebook_login'):
            api_mode = 'auto'

        ok, info, err = verify_and_discover_account(access_token, account_id=account_id, mode=api_mode)
        if not ok:
            return jsonify({'ok': False, 'error': err}), 400

        set_setting(db, 'ig_access_token', access_token)
        set_setting(db, 'ig_account_id', info['account_id'])
        set_setting(db, 'ig_username', info['username'])
        set_setting(db, 'ig_api_mode', info.get('api_mode') or api_mode)
        clear_settings_cache()
        status = get_instagram_status(db=db)
    finally:
        db.close()

    try:
        from ..audit import log_event
        log_event(
            category='admin',
            action='instagram.api_connected',
            details=f"Instagram API oficial conectada: @{info['username']} (ID {info['account_id']}, modo={info.get('api_mode')})",
            severity='info',
            actor_type='admin',
            actor_id=session.get('user_id'),
            actor_name=session.get('username'),
            target=f"instagram:@{info['username']}",
        )
    except Exception:
        pass

    return jsonify({
        'ok': True,
        'message': f"¡Conectado oficialmente a @{info['username']} (ID: {info['account_id']})! Ya podés publicar Posts y Stories en 1 clic.",
        'ig_status': status,
    })


@admin_bp.route('/api/marketing/publish-instagram', methods=['POST'])
@require_login
def api_marketing_publish_instagram():
    """
    Publica la pieza 1080p generada (Post 1:1 o Story 9:16) directamente en Instagram
    usando la API Oficial de Meta (Instagram Content Publishing API).
    """
    from ..instagram_api import (
        publish_instagram_image,
        save_temp_instagram_jpeg,
    )

    data = request.get_json(force=True, silent=True) or {}
    image_data = data.get('image_data') or ''
    caption = (data.get('caption') or '').strip()
    media_format = (data.get('format') or 'post').strip().lower()
    if media_format not in ('post', 'story'):
        media_format = 'post'
    sku = (data.get('sku') or '').strip()

    if media_format == 'post' and not caption:
        return jsonify({'ok': False, 'code': 'missing_caption', 'error': 'La descripción del post no puede estar vacía.'}), 400

    ok_img, filename, img_err = save_temp_instagram_jpeg(image_data)
    if not ok_img:
        return jsonify({'ok': False, 'code': 'invalid_image', 'error': img_err}), 400

    # Build public HTTPS URL so Meta's fetcher can download the 1080p JPEG
    host = (request.host or '').lower()
    public_base = (os.environ.get('PUBLIC_BASE_URL') or '').strip().rstrip('/')
    if public_base:
        base_url = public_base
    elif 'siyash.cl' in host:
        base_url = 'https://siyash.cl'
    else:
        base_url = request.url_root.rstrip('/')
    image_url = f"{base_url}/media/ig-publish/{filename}"

    db = get_db()
    try:
        result = publish_instagram_image(db, image_url, caption=caption, media_format=media_format)
    finally:
        db.close()

    try:
        from ..audit import log_event
        log_event(
            category='admin',
            action='instagram.published' if result.get('ok') else 'instagram.publish_failed',
            details=f"Publicación {media_format} (sku={sku or 'comunicado'}): {result.get('message') or result.get('error')}",
            severity='info' if result.get('ok') else 'warning',
            actor_type='admin',
            actor_id=session.get('user_id'),
            actor_name=session.get('username'),
            target=f"instagram:{media_format}:{sku or 'comunicado'}",
        )
    except Exception:
        pass

    status_code = 200 if result.get('ok') else (400 if result.get('code') in ('not_configured', 'invalid_image_url') else 502)
    return jsonify(result), status_code


# ==============================================================================
# ADMIN: GESTIÓN DE RESEÑAS & LINKS DE INVITACIÓN
# ==============================================================================

def _build_review_invite_base_url():
    host = (request.host or '').lower()
    if 'siyash.cl' in host:
        return 'https://siyash.cl'
    return request.url_root.rstrip('/')


def _format_whatsapp_review_url(invite_url, nombre=None, telefono=None, product_nombre=None):
    import urllib.parse
    saludo = f"Hola {nombre}!" if nombre else "¡Hola!"
    perfume_txt = f" con {product_nombre}" if product_nombre else ""
    msg = (
        f"{saludo} Gracias por elegir Siyash Perfumería. "
        f"Nos encantaría conocer tu opinión sobre tu experiencia{perfume_txt}. "
        f"Puedes dejar tu reseña aquí en menos de 1 minuto (sin crear cuenta): {invite_url}"
    )
    encoded = urllib.parse.quote(msg, safe='')
    digits = ''.join(ch for ch in str(telefono or '') if ch.isdigit())
    if len(digits) == 9 and digits.startswith('9'):
        digits = '56' + digits
    if digits:
        return f"https://wa.me/{digits}?text={encoded}"
    return f"https://wa.me/?text={encoded}"


@admin_bp.route('/admin/resenas', methods=['GET'])
@require_login
def admin_resenas():
    visibility = (request.args.get('visibility') or 'all').strip().lower()
    if visibility not in ('all', 'visible', 'hidden'):
        visibility = 'all'
    q = (request.args.get('q') or '').strip()

    db = get_db()
    cur = db.cursor(dictionary=True)

    conds = []
    params = []
    if visibility == 'visible':
        conds.append('is_visible = 1')
    elif visibility == 'hidden':
        conds.append('is_visible = 0')
    if q:
        conds.append('(autor_nombre LIKE %s OR comentario LIKE %s OR titulo LIKE %s OR product_nombre LIKE %s)')
        like = f'%{q}%'
        params.extend([like, like, like, like])

    where_sql = (' WHERE ' + ' AND '.join(conds)) if conds else ''
    cur.execute(f'''
        SELECT id, customer_id, invite_id, order_id, product_sku, product_nombre,
               autor_nombre, autor_ciudad, autor_email, rating, titulo, comentario,
               is_verified, is_visible, source, created_at
        FROM reviews
        {where_sql}
        ORDER BY created_at DESC, id DESC
        LIMIT 200
    ''', params)
    reviews = cur.fetchall() or []

    cur.execute('''
        SELECT COUNT(*) AS total,
               COALESCE(SUM(CASE WHEN is_visible = 1 THEN 1 ELSE 0 END), 0) AS visibles,
               COALESCE(SUM(CASE WHEN is_visible = 0 THEN 1 ELSE 0 END), 0) AS ocultas,
               ROUND(AVG(CASE WHEN is_visible = 1 THEN rating END), 1) AS promedio
        FROM reviews
    ''')
    rev_kpi = cur.fetchone() or {}

    cur.execute('''
        SELECT COUNT(*) AS links_activos
        FROM review_invites
        WHERE is_active = 1 AND (max_uses = 0 OR uses_count < max_uses)
    ''')
    inv_kpi = cur.fetchone() or {}

    kpi = {
        'total': int(rev_kpi.get('total') or 0),
        'visibles': int(rev_kpi.get('visibles') or 0),
        'ocultas': int(rev_kpi.get('ocultas') or 0),
        'promedio': float(rev_kpi.get('promedio') or 0),
        'links_activos': int(inv_kpi.get('links_activos') or 0),
    }

    cur.execute('''
        SELECT id, token, nombre_sugerido, email_sugerido, telefono_sugerido,
               product_sku, product_nombre, order_id, max_uses, uses_count,
               is_active, created_at
        FROM review_invites
        ORDER BY created_at DESC, id DESC
        LIMIT 50
    ''')
    invites = cur.fetchall() or []

    base_url = _build_review_invite_base_url()
    for inv in invites:
        inv_url = f"{base_url}/resenar/{inv['token']}"
        inv['invite_url'] = inv_url
        inv['whatsapp_url'] = _format_whatsapp_review_url(
            inv_url,
            nombre=inv.get('nombre_sugerido'),
            telefono=inv.get('telefono_sugerido'),
            product_nombre=inv.get('product_nombre'),
        )
        max_u = int(inv.get('max_uses') if inv.get('max_uses') is not None else 1)
        used_u = int(inv.get('uses_count') or 0)
        inv['is_exhausted'] = bool(max_u > 0 and used_u >= max_u)

    cur.execute('''
        SELECT sku, nombre, linea
        FROM products
        WHERE is_active = 1
        ORDER BY linea, nombre
        LIMIT 500
    ''')
    products = cur.fetchall() or []

    return render_template(
        'admin_resenas.html',
        reviews=reviews,
        invites=invites,
        products=products,
        kpi=kpi,
        visibility=visibility,
        q=q,
    )


@admin_bp.route('/admin/resenas/<int:review_id>/toggle', methods=['POST'])
@require_login
def admin_resenas_toggle(review_id):
    from .store import clear_store_cache

    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('SELECT id, is_visible FROM reviews WHERE id = %s LIMIT 1', [review_id])
    rev = cur.fetchone()
    if not rev:
        flash('Reseña no encontrada.', 'error')
        return redirect(url_for('admin.admin_resenas'))

    cur.execute('''
        UPDATE reviews
        SET is_visible = CASE WHEN is_visible = 1 THEN 0 ELSE 1 END
        WHERE id = %s
    ''', [review_id])
    if hasattr(db, 'commit'):
        db.commit()

    clear_store_cache()
    now_visible = not bool(rev.get('is_visible'))
    if now_visible:
        flash(f'Reseña #{review_id} ahora está VISIBLE en la tienda.', 'success')
    else:
        flash(f'Reseña #{review_id} fue OCULTADA de la tienda.', 'success')
    return redirect(url_for('admin.admin_resenas'))


@admin_bp.route('/admin/resenas/<int:review_id>/eliminar', methods=['POST'])
@require_login
def admin_resenas_eliminar(review_id):
    from .store import clear_store_cache

    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('DELETE FROM reviews WHERE id = %s', [review_id])
    if hasattr(db, 'commit'):
        db.commit()

    clear_store_cache()
    flash(f'Reseña #{review_id} eliminada permanentemente.', 'success')
    return redirect(url_for('admin.admin_resenas'))


@admin_bp.route('/admin/resenas/crear-link', methods=['POST'])
@require_login
def admin_resenas_crear_link():
    import secrets

    nombre_sugerido = (request.form.get('nombre_sugerido') or '').strip()[:200] or None
    email_sugerido = (request.form.get('email_sugerido') or '').strip()[:200] or None
    telefono_sugerido = (request.form.get('telefono_sugerido') or '').strip()[:50] or None
    product_sku_raw = (request.form.get('product_sku') or '').strip()[:100]
    product_nombre_fallback = (request.form.get('product_nombre') or '').strip()[:255] or None
    order_id_raw = (request.form.get('order_id') or '').strip()
    max_uses_raw = (request.form.get('max_uses') or '1').strip()

    order_id = None
    if order_id_raw:
        try:
            oid = int(order_id_raw)
            if oid > 0:
                order_id = oid
        except ValueError:
            order_id = None

    try:
        parsed_max = int(max_uses_raw)
        max_uses = 0 if parsed_max == 0 else max(1, parsed_max)
    except ValueError:
        max_uses = 1

    # En links públicos reutilizables no precargar datos personales de un tercero
    if max_uses == 0:
        email_sugerido = None
        telefono_sugerido = None

    db = get_db()
    cur = db.cursor(dictionary=True)

    product_sku = None
    product_nombre = product_nombre_fallback
    if product_sku_raw:
        cur.execute('SELECT sku, nombre FROM products WHERE LOWER(sku) = LOWER(%s) LIMIT 1', [product_sku_raw])
        prod_row = cur.fetchone()
        if prod_row:
            product_sku = prod_row['sku']
            product_nombre = prod_row['nombre']
        else:
            product_sku = product_sku_raw

    token = secrets.token_urlsafe(16)
    cur.execute('''
        INSERT INTO review_invites
            (token, nombre_sugerido, email_sugerido, telefono_sugerido,
             product_sku, product_nombre, order_id, max_uses, uses_count, is_active)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, 1)
    ''', [
        token,
        nombre_sugerido,
        email_sugerido,
        telefono_sugerido,
        product_sku,
        product_nombre,
        order_id,
        max_uses,
    ])
    if hasattr(db, 'commit'):
        db.commit()

    invite_url = f"{_build_review_invite_base_url()}/resenar/{token}"
    flash(f'Link de invitación generado y listo para compartir: {invite_url}', 'success')
    return redirect(url_for('admin.admin_resenas'))


@admin_bp.route('/admin/resenas/links/<int:invite_id>/toggle', methods=['POST'])
@require_login
def admin_resenas_link_toggle(invite_id):
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('SELECT id, is_active FROM review_invites WHERE id = %s LIMIT 1', [invite_id])
    inv = cur.fetchone()
    if not inv:
        flash('Link de invitación no encontrado.', 'error')
        return redirect(url_for('admin.admin_resenas'))

    cur.execute('''
        UPDATE review_invites
        SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END
        WHERE id = %s
    ''', [invite_id])
    if hasattr(db, 'commit'):
        db.commit()

    now_active = not bool(inv.get('is_active'))
    flash(
        f'Link #{invite_id} {"activado" if now_active else "desactivado"} correctamente.',
        'success'
    )
    return redirect(url_for('admin.admin_resenas'))


@admin_bp.route('/admin/resenas/links/<int:invite_id>/eliminar', methods=['POST'])
@require_login
def admin_resenas_link_eliminar(invite_id):
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute('DELETE FROM review_invites WHERE id = %s', [invite_id])
    if hasattr(db, 'commit'):
        db.commit()

    flash(f'Link de invitación #{invite_id} eliminado (las reseñas ya publicadas se conservan).', 'success')
    return redirect(url_for('admin.admin_resenas'))


# ==============================================================================
# GESTIÓN DE ADMINISTRADORES (/admin/administradores)
# ==============================================================================

_ADMIN_ROLES = ('superadmin', 'admin', 'operador')
_ADMIN_USERNAME_PATTERN = r'^[a-zA-Z0-9._-]{3,50}$'


def _get_current_admin_role(cur):
    """Resolve current admin's authoritative role from DB (with safe fallback for mocked tests)."""
    uid = session.get('user_id')
    if not uid:
        return 'operador'
    try:
        cur.execute('SELECT role FROM users WHERE id = %s LIMIT 1', [uid])
        row = cur.fetchone()
        if isinstance(row, dict):
            role = (row.get('role') or 'admin').strip().lower()
            if role not in _ADMIN_ROLES:
                role = 'admin'
            session['user_role'] = role
            return role
    except Exception:
        pass
    fallback = (session.get('user_role') or 'superadmin').strip().lower()
    return fallback if fallback in _ADMIN_ROLES else 'admin'


def _deny_unauthorized_admin(details, target=None, redirect_endpoint='admin.admin_administradores'):
    from ..audit import log_event
    log_event(
        category='mitigacion',
        action='mitigation.unauthorized_admin_action',
        details=details,
        severity='warning',
        actor_type='admin',
        actor_id=session.get('user_id'),
        actor_name=session.get('username'),
        target=target,
    )
    flash('No tienes permisos suficientes para realizar esta acción.', 'error')
    return redirect(url_for(redirect_endpoint))


@admin_bp.route('/admin/administradores', methods=['GET'])
@require_login
def admin_administradores():
    db = get_db()
    cur = db.cursor(dictionary=True)
    current_role = _get_current_admin_role(cur)
    cur.execute('''
        SELECT id, username, full_name, email, role, is_active,
               last_login_at, last_login_ip, created_by, created_at
        FROM users
        ORDER BY id ASC
    ''')
    admins = cur.fetchall() or []
    cur.close()

    total = len(admins)
    activos = sum(1 for a in admins if int(a.get('is_active') if a.get('is_active') is not None else 1) == 1)
    suspendidos = total - activos
    superadmins = sum(1 for a in admins if (a.get('role') or 'admin') == 'superadmin')

    kpis = {
        'total': total,
        'activos': activos,
        'suspendidos': suspendidos,
        'superadmins': superadmins,
    }
    return render_template(
        'admin_administradores.html',
        admins=admins,
        kpis=kpis,
        current_user_id=session.get('user_id'),
        current_role=current_role,
        roles=_ADMIN_ROLES,
    )


@admin_bp.route('/admin/administradores/crear', methods=['POST'])
@require_login
def admin_administrador_crear():
    import re
    from werkzeug.security import generate_password_hash
    from ..audit import log_event

    username = (request.form.get('username') or '').strip().lower()
    full_name = (request.form.get('full_name') or '').strip()[:150] or None
    email = (request.form.get('email') or '').strip().lower()[:200] or None
    role = (request.form.get('role') or 'admin').strip().lower()
    password = request.form.get('password') or ''
    password_confirm = request.form.get('password_confirm') or ''

    db = get_db()
    cur = db.cursor(dictionary=True)
    current_role = _get_current_admin_role(cur)

    if current_role == 'operador' or current_role not in ('superadmin', 'admin'):
        cur.close()
        return _deny_unauthorized_admin(
            f'Rol {current_role} intentó crear administrador ({username})',
            target=f'admin:{username}' if username else 'users',
        )

    if current_role == 'admin' and role == 'superadmin':
        cur.close()
        return _deny_unauthorized_admin(
            f'Rol admin intentó crear cuenta superadmin ({username})',
            target=f'admin:{username}' if username else 'users',
        )

    if not re.match(_ADMIN_USERNAME_PATTERN, username):
        cur.close()
        flash('El nombre de usuario debe tener entre 3 y 50 caracteres (solo letras, números, punto, guión y guión bajo).', 'error')
        return redirect(url_for('admin.admin_administradores'))

    if role not in _ADMIN_ROLES:
        cur.close()
        flash('Rol administrativo no válido.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    if len(password) < 8:
        cur.close()
        flash('La contraseña debe tener al menos 8 caracteres.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    if password != password_confirm:
        cur.close()
        flash('Las contraseñas no coinciden.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    cur.execute('SELECT id FROM users WHERE LOWER(username) = %s LIMIT 1', [username])
    if cur.fetchone():
        cur.close()
        flash(f"El usuario '{username}' ya existe.", 'error')
        return redirect(url_for('admin.admin_administradores'))

    cur.execute(
        '''INSERT INTO users (username, password_hash, full_name, email, role, is_active, created_by)
           VALUES (%s, %s, %s, %s, %s, 1, %s)''',
        [username, generate_password_hash(password), full_name, email, role, session.get('username')],
    )
    if hasattr(db, 'commit'):
        db.commit()
    cur.close()

    log_event(
        category='admin',
        action='admin.user_created',
        details=f'Administrador creado con rol {role}',
        severity='success',
        actor_type='admin',
        actor_id=session.get('user_id'),
        actor_name=session.get('username'),
        target=f'admin:{username}',
    )
    flash(f"Administrador '{username}' creado correctamente.", 'success')
    return redirect(url_for('admin.admin_administradores'))


@admin_bp.route('/admin/administradores/<int:admin_id>/clave', methods=['POST'])
@require_login
def admin_administrador_clave(admin_id):
    from werkzeug.security import generate_password_hash
    from ..audit import log_event

    password = request.form.get('password') or ''
    password_confirm = request.form.get('password_confirm') or ''

    db = get_db()
    cur = db.cursor(dictionary=True)
    current_role = _get_current_admin_role(cur)

    if current_role == 'operador' or current_role not in ('superadmin', 'admin'):
        cur.close()
        return _deny_unauthorized_admin(
            f'Rol {current_role} intentó cambiar contraseña de admin #{admin_id}',
            target=f'admin_id:{admin_id}',
        )

    cur.execute('SELECT id, username, role, is_active FROM users WHERE id = %s LIMIT 1', [admin_id])
    target = cur.fetchone()
    if not target:
        cur.close()
        flash('Administrador no encontrado.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    if current_role == 'admin' and (target.get('role') or 'admin') == 'superadmin':
        cur.close()
        return _deny_unauthorized_admin(
            f"Rol admin intentó cambiar contraseña de superadmin ({target['username']})",
            target=f"admin:{target['username']}",
        )

    if len(password) < 8:
        cur.close()
        flash('La nueva contraseña debe tener al menos 8 caracteres.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    if password != password_confirm:
        cur.close()
        flash('Las contraseñas no coinciden.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    cur.execute(
        'UPDATE users SET password_hash = %s WHERE id = %s',
        [generate_password_hash(password), admin_id],
    )
    if hasattr(db, 'commit'):
        db.commit()
    cur.close()

    log_event(
        category='admin',
        action='admin.password_changed',
        details='Contraseña de administrador actualizada',
        severity='warning',
        actor_type='admin',
        actor_id=session.get('user_id'),
        actor_name=session.get('username'),
        target=f"admin:{target['username']}",
    )
    flash(f"Contraseña actualizada para '{target['username']}'.", 'success')
    return redirect(url_for('admin.admin_administradores'))


@admin_bp.route('/admin/administradores/<int:admin_id>/editar', methods=['POST'])
@require_login
def admin_administrador_editar(admin_id):
    from ..audit import log_event

    full_name = (request.form.get('full_name') or '').strip()[:150] or None
    email = (request.form.get('email') or '').strip().lower()[:200] or None
    role = (request.form.get('role') or 'admin').strip().lower()

    db = get_db()
    cur = db.cursor(dictionary=True)
    current_role = _get_current_admin_role(cur)

    if current_role == 'operador' or current_role not in ('superadmin', 'admin'):
        cur.close()
        return _deny_unauthorized_admin(
            f'Rol {current_role} intentó editar admin #{admin_id}',
            target=f'admin_id:{admin_id}',
        )

    if role not in _ADMIN_ROLES:
        cur.close()
        flash('Rol administrativo no válido.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    cur.execute('SELECT id, username, role, is_active FROM users WHERE id = %s LIMIT 1', [admin_id])
    target = cur.fetchone()
    if not target:
        cur.close()
        flash('Administrador no encontrado.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    is_target_super = (target.get('role') or 'admin') == 'superadmin'
    if current_role == 'admin' and (is_target_super or role == 'superadmin'):
        cur.close()
        return _deny_unauthorized_admin(
            f"Rol admin intentó editar superadmin o promover a superadmin ({target['username']})",
            target=f"admin:{target['username']}",
        )

    is_target_active = int(target.get('is_active') if target.get('is_active') is not None else 1) == 1
    if is_target_super and is_target_active and role != 'superadmin':
        cur.execute(
            "SELECT COUNT(*) AS cnt FROM users WHERE role = 'superadmin' AND is_active = 1 AND id != %s",
            [admin_id],
        )
        other_supers = int((cur.fetchone() or {}).get('cnt') or 0)
        if other_supers == 0:
            cur.close()
            flash('No puedes degradar al último Superadmin activo del sistema.', 'error')
            return redirect(url_for('admin.admin_administradores'))

    cur.execute(
        'UPDATE users SET full_name = %s, email = %s, role = %s WHERE id = %s',
        [full_name, email, role, admin_id],
    )
    if hasattr(db, 'commit'):
        db.commit()
    cur.close()

    if admin_id == session.get('user_id'):
        session['user_role'] = role

    log_event(
        category='admin',
        action='admin.user_updated',
        details=f'Datos actualizados (rol: {role})',
        severity='info',
        actor_type='admin',
        actor_id=session.get('user_id'),
        actor_name=session.get('username'),
        target=f"admin:{target['username']}",
    )
    flash(f"Administrador '{target['username']}' actualizado correctamente.", 'success')
    return redirect(url_for('admin.admin_administradores'))


@admin_bp.route('/admin/administradores/<int:admin_id>/toggle', methods=['POST'])
@require_login
def admin_administrador_toggle(admin_id):
    from ..audit import log_event

    db = get_db()
    cur = db.cursor(dictionary=True)
    current_role = _get_current_admin_role(cur)

    if current_role == 'operador' or current_role not in ('superadmin', 'admin'):
        cur.close()
        return _deny_unauthorized_admin(
            f'Rol {current_role} intentó suspender/activar admin #{admin_id}',
            target=f'admin_id:{admin_id}',
        )

    if admin_id == session.get('user_id'):
        cur.close()
        flash('No puedes suspender tu propia cuenta de administrador.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    cur.execute('SELECT id, username, role, is_active FROM users WHERE id = %s LIMIT 1', [admin_id])
    target = cur.fetchone()
    if not target:
        cur.close()
        flash('Administrador no encontrado.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    is_target_super = (target.get('role') or 'admin') == 'superadmin'
    if current_role == 'admin' and is_target_super:
        cur.close()
        return _deny_unauthorized_admin(
            f"Rol admin intentó suspender/activar superadmin ({target['username']})",
            target=f"admin:{target['username']}",
        )

    currently_active = int(target.get('is_active') if target.get('is_active') is not None else 1) == 1
    if currently_active:
        cur.execute('SELECT COUNT(*) AS cnt FROM users WHERE is_active = 1 AND id != %s', [admin_id])
        other_active = int((cur.fetchone() or {}).get('cnt') or 0)
        if other_active == 0:
            cur.close()
            flash('No puedes suspender al último administrador activo.', 'error')
            return redirect(url_for('admin.admin_administradores'))
        if is_target_super:
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM users WHERE role = 'superadmin' AND is_active = 1 AND id != %s",
                [admin_id],
            )
            other_supers = int((cur.fetchone() or {}).get('cnt') or 0)
            if other_supers == 0:
                cur.close()
                flash('No puedes suspender al último Superadmin activo.', 'error')
                return redirect(url_for('admin.admin_administradores'))

    new_status = 0 if currently_active else 1
    cur.execute('UPDATE users SET is_active = %s WHERE id = %s', [new_status, admin_id])
    if hasattr(db, 'commit'):
        db.commit()
    cur.close()

    estado_lbl = 'activado' if new_status == 1 else 'suspendido'
    log_event(
        category='admin',
        action='admin.user_toggled',
        details=f'Estado cambiado a {estado_lbl}',
        severity='warning',
        actor_type='admin',
        actor_id=session.get('user_id'),
        actor_name=session.get('username'),
        target=f"admin:{target['username']}",
    )
    flash(f"Administrador '{target['username']}' {estado_lbl} correctamente.", 'success')
    return redirect(url_for('admin.admin_administradores'))


@admin_bp.route('/admin/administradores/<int:admin_id>/eliminar', methods=['POST'])
@require_login
def admin_administrador_eliminar(admin_id):
    from ..audit import log_event

    db = get_db()
    cur = db.cursor(dictionary=True)
    current_role = _get_current_admin_role(cur)

    if current_role == 'operador' or current_role not in ('superadmin', 'admin'):
        cur.close()
        return _deny_unauthorized_admin(
            f'Rol {current_role} intentó eliminar admin #{admin_id}',
            target=f'admin_id:{admin_id}',
        )

    if admin_id == session.get('user_id'):
        cur.close()
        flash('No puedes eliminar tu propia cuenta de administrador.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    cur.execute('SELECT id, username, role, is_active FROM users WHERE id = %s LIMIT 1', [admin_id])
    target = cur.fetchone()
    if not target:
        cur.close()
        flash('Administrador no encontrado.', 'error')
        return redirect(url_for('admin.admin_administradores'))

    is_target_super = (target.get('role') or 'admin') == 'superadmin'
    if current_role == 'admin' and is_target_super:
        cur.close()
        return _deny_unauthorized_admin(
            f"Rol admin intentó eliminar superadmin ({target['username']})",
            target=f"admin:{target['username']}",
        )

    is_target_active = int(target.get('is_active') if target.get('is_active') is not None else 1) == 1
    if is_target_active:
        cur.execute('SELECT COUNT(*) AS cnt FROM users WHERE is_active = 1 AND id != %s', [admin_id])
        other_active = int((cur.fetchone() or {}).get('cnt') or 0)
        if other_active == 0:
            cur.close()
            flash('No puedes eliminar al último administrador activo.', 'error')
            return redirect(url_for('admin.admin_administradores'))
        if is_target_super:
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM users WHERE role = 'superadmin' AND is_active = 1 AND id != %s",
                [admin_id],
            )
            other_supers = int((cur.fetchone() or {}).get('cnt') or 0)
            if other_supers == 0:
                cur.close()
                flash('No puedes eliminar al último Superadmin activo.', 'error')
                return redirect(url_for('admin.admin_administradores'))

    cur.execute('DELETE FROM users WHERE id = %s', [admin_id])
    if hasattr(db, 'commit'):
        db.commit()
    cur.close()

    log_event(
        category='admin',
        action='admin.user_deleted',
        details='Cuenta administrativa eliminada permanentemente',
        severity='danger',
        actor_type='admin',
        actor_id=session.get('user_id'),
        actor_name=session.get('username'),
        target=f"admin:{target['username']}",
    )
    flash(f"Administrador '{target['username']}' eliminado permanentemente.", 'success')
    return redirect(url_for('admin.admin_administradores'))


# ==============================================================================
# CENTRO UNIFICADO DE LOGS & MITIGACIÓN (/admin/logs)
# ==============================================================================

_LOG_VALID_CATEGORIES = ('all', 'mitigacion', 'admin', 'cliente', 'sistema')
_LOG_VALID_SEVERITIES = ('all', 'danger', 'warning', 'success', 'info')
_LOG_PRUNE_ALLOWLIST = ('30', '90', '180')


def _csv_safe(val):
    """Neutralize spreadsheet formula injection characters in CSV exports."""
    if val is None:
        return ''
    s = str(val)
    if s and s[0] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + s
    return s


def _build_logs_filters(args):
    category = (args.get('category') or 'all').strip().lower()
    if category not in _LOG_VALID_CATEGORIES:
        category = 'all'

    severity = (args.get('severity') or 'all').strip().lower()
    if severity not in _LOG_VALID_SEVERITIES:
        severity = 'all'

    q = (args.get('q') or '').strip()[:150]
    desde = (args.get('desde') or '').strip()
    hasta = (args.get('hasta') or '').strip()

    if desde:
        try:
            datetime.strptime(desde, '%Y-%m-%d')
        except ValueError:
            desde = ''
    if hasta:
        try:
            datetime.strptime(hasta, '%Y-%m-%d')
        except ValueError:
            hasta = ''

    conds = []
    params = []
    if category != 'all':
        conds.append('category = %s')
        params.append(category)
    if severity != 'all':
        conds.append('severity = %s')
        params.append(severity)
    if q:
        like_q = f'%{q}%'
        conds.append(
            '(actor_name LIKE %s OR action LIKE %s OR target LIKE %s OR ip_address LIKE %s OR path LIKE %s OR details LIKE %s)'
        )
        params.extend([like_q, like_q, like_q, like_q, like_q, like_q])
    if desde:
        conds.append('created_at >= %s')
        params.append(f'{desde} 00:00:00')
    if hasta:
        conds.append('created_at <= %s')
        params.append(f'{hasta} 23:59:59')

    where_sql = (' WHERE ' + ' AND '.join(conds)) if conds else ''
    return {
        'category': category,
        'severity': severity,
        'q': q,
        'desde': desde,
        'hasta': hasta,
        'where_sql': where_sql,
        'params': params,
    }


@admin_bp.route('/admin/logs', methods=['GET'])
@require_login
def admin_logs():
    filters = _build_logs_filters(request.args)
    try:
        page = max(1, int(request.args.get('page') or 1))
    except (TypeError, ValueError):
        page = 1
    per_page = 50
    offset = (page - 1) * per_page

    db = get_db()
    cur = db.cursor(dictionary=True)
    current_role = _get_current_admin_role(cur)

    cur.execute('''
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN category = 'mitigacion' AND created_at >= DATE_SUB(NOW(), INTERVAL 24 HOUR) THEN 1 ELSE 0 END) AS mitigacion_24h,
            SUM(CASE WHEN category = 'mitigacion' THEN 1 ELSE 0 END) AS mitigacion_total,
            SUM(CASE WHEN category = 'admin' THEN 1 ELSE 0 END) AS admin_total,
            SUM(CASE WHEN category = 'cliente' THEN 1 ELSE 0 END) AS cliente_total,
            SUM(CASE WHEN category = 'sistema' THEN 1 ELSE 0 END) AS sistema_total
        FROM audit_logs
    ''')
    kpi_row = cur.fetchone() or {}
    kpis = {
        'total': int(kpi_row.get('total') or 0),
        'mitigacion_24h': int(kpi_row.get('mitigacion_24h') or 0),
        'mitigacion_total': int(kpi_row.get('mitigacion_total') or 0),
        'admin_total': int(kpi_row.get('admin_total') or 0),
        'cliente_total': int(kpi_row.get('cliente_total') or 0),
        'sistema_total': int(kpi_row.get('sistema_total') or 0),
    }

    cur.execute(
        f"SELECT COUNT(*) AS cnt FROM audit_logs{filters['where_sql']}",
        filters['params'],
    )
    filtered_total = int((cur.fetchone() or {}).get('cnt') or 0)
    total_pages = max(1, (filtered_total + per_page - 1) // per_page)
    if page > total_pages:
        page = total_pages
        offset = (page - 1) * per_page

    cur.execute(
        f'''SELECT id, category, severity, action, actor_type, actor_id, actor_name,
                   target, ip_address, user_agent, method, path, details, created_at
            FROM audit_logs{filters['where_sql']}
            ORDER BY created_at DESC, id DESC
            LIMIT %s OFFSET %s''',
        filters['params'] + [per_page, offset],
    )
    logs = cur.fetchall() or []
    cur.close()

    return render_template(
        'admin_logs.html',
        logs=logs,
        kpis=kpis,
        category=filters['category'],
        severity=filters['severity'],
        q=filters['q'],
        desde=filters['desde'],
        hasta=filters['hasta'],
        page=page,
        per_page=per_page,
        filtered_total=filtered_total,
        total_pages=total_pages,
        current_role=current_role,
    )


@admin_bp.route('/admin/logs/export', methods=['GET'])
@require_login
def admin_logs_export():
    import csv
    import io
    from ..audit import log_event

    filters = _build_logs_filters(request.args)
    db = get_db()
    cur = db.cursor(dictionary=True)
    cur.execute(
        f'''SELECT id, created_at, category, severity, action, actor_type, actor_id,
                   actor_name, target, ip_address, method, path, details
            FROM audit_logs{filters['where_sql']}
            ORDER BY created_at DESC, id DESC
            LIMIT 5000''',
        filters['params'],
    )
    rows = cur.fetchall() or []
    cur.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        'id', 'created_at', 'category', 'severity', 'action',
        'actor_type', 'actor_id', 'actor_name', 'target',
        'ip_address', 'method', 'path', 'details',
    ])
    for r in rows:
        created_val = r.get('created_at')
        if hasattr(created_val, 'strftime'):
            created_str = created_val.strftime('%Y-%m-%d %H:%M:%S')
        else:
            created_str = str(created_val or '')
        writer.writerow([
            _csv_safe(r.get('id')),
            _csv_safe(created_str),
            _csv_safe(r.get('category')),
            _csv_safe(r.get('severity')),
            _csv_safe(r.get('action')),
            _csv_safe(r.get('actor_type')),
            _csv_safe(r.get('actor_id')),
            _csv_safe(r.get('actor_name')),
            _csv_safe(r.get('target')),
            _csv_safe(r.get('ip_address')),
            _csv_safe(r.get('method')),
            _csv_safe(r.get('path')),
            _csv_safe(r.get('details')),
        ])

    log_event(
        category='admin',
        action='admin.logs_exported',
        details=f"Exportados {len(rows)} registros (category={filters['category']}, severity={filters['severity']})",
        severity='info',
        actor_type='admin',
        actor_id=session.get('user_id'),
        actor_name=session.get('username'),
        target='audit_logs',
    )

    resp = make_response(output.getvalue())
    resp.headers['Content-Type'] = 'text/csv; charset=utf-8'
    resp.headers['Content-Disposition'] = 'attachment; filename=siyash_audit_logs.csv'
    return resp


@admin_bp.route('/admin/logs/limpiar', methods=['POST'])
@require_login
def admin_logs_limpiar():
    from ..audit import log_event

    db = get_db()
    cur_role = db.cursor(dictionary=True)
    current_role = _get_current_admin_role(cur_role)
    cur_role.close()
    if current_role != 'superadmin':
        return _deny_unauthorized_admin(
            f'Rol {current_role} intentó depurar registros de auditoría',
            target='audit_logs',
            redirect_endpoint='admin.admin_logs',
        )

    days_raw = (request.form.get('days') or '').strip()
    if days_raw not in _LOG_PRUNE_ALLOWLIST:
        flash('Ventana de depuración no válida. Selecciona 30, 90 o 180 días.', 'error')
        return redirect(url_for('admin.admin_logs'))

    days = int(days_raw)
    cur = db.cursor()
    cur.execute(
        'DELETE FROM audit_logs WHERE created_at < DATE_SUB(NOW(), INTERVAL %s DAY)',
        [days],
    )
    deleted = int(cur.rowcount or 0)
    if hasattr(db, 'commit'):
        db.commit()
    cur.close()

    log_event(
        category='admin',
        action='admin.logs_pruned',
        details=f'Purgados {deleted} registros con antigüedad > {days} días',
        severity='warning',
        actor_type='admin',
        actor_id=session.get('user_id'),
        actor_name=session.get('username'),
        target='audit_logs',
    )
    flash(f'Depuración completada: {deleted} registro(s) con más de {days} días eliminados.', 'success')
    return redirect(url_for('admin.admin_logs'))



