import os
import json
import time
import mysql.connector
from mysql.connector import pooling
from flask import g, has_app_context, current_app
from werkzeug.security import generate_password_hash

DB_CONFIG = {
    'host': os.environ.get('MYSQL_HOST', 'db'),
    'user': os.environ.get('MYSQL_USER', 'perfumes'),
    'password': os.environ.get('MYSQL_PASSWORD', 'perfumes'),
    'database': os.environ.get('MYSQL_DATABASE', 'perfumes'),
    'charset': 'utf8mb4',
    'autocommit': True,
}

_connection_pool = None
_direct_db_backoff_until = 0.0
_direct_db_backoff_host = None

def _get_pool():
    global _connection_pool
    if _connection_pool is None:
        try:
            _connection_pool = pooling.MySQLConnectionPool(
                pool_name="siyash_pool",
                pool_size=10,
                pool_reset_session=True,
                **DB_CONFIG
            )
        except Exception:
            _connection_pool = None
    return _connection_pool

def get_db_direct():
    """Return a fresh DB connection independent of Flask's request-scoped g._database.
    Uses a short failure backoff so non-critical audit/check calls fail fast if DB is down.
    """
    global _direct_db_backoff_until, _direct_db_backoff_host
    host = DB_CONFIG.get('host')
    now = time.monotonic()
    if _direct_db_backoff_host == host and now < _direct_db_backoff_until:
        raise ConnectionError("MySQL temporarily unavailable (backoff)")

    if _connection_pool is not None:
        try:
            return _connection_pool.get_connection()
        except Exception:
            pass

    try:
        conn = mysql.connector.connect(connect_timeout=2, **DB_CONFIG)
        _direct_db_backoff_until = 0.0
        _direct_db_backoff_host = None
        return conn
    except Exception:
        is_testing = False
        try:
            if has_app_context():
                is_testing = bool(current_app.config.get('TESTING'))
        except Exception:
            pass
        _direct_db_backoff_host = host
        _direct_db_backoff_until = time.monotonic() + (30.0 if is_testing else 5.0)
        raise

def get_db():
    if has_app_context():
        if not hasattr(g, '_database') or g._database is None or not g._database.is_connected():
            pool = _get_pool()
            if pool:
                try:
                    g._database = pool.get_connection()
                except Exception:
                    g._database = mysql.connector.connect(**DB_CONFIG)
            else:
                g._database = mysql.connector.connect(**DB_CONFIG)
        return g._database
    else:
        pool = _get_pool()
        if pool:
            try:
                return pool.get_connection()
            except Exception:
                return mysql.connector.connect(**DB_CONFIG)
        return mysql.connector.connect(**DB_CONFIG)

def close_db_connection(exception=None):
    db = getattr(g, '_database', None)
    if db is not None:
        try:
            db.close()
        except Exception:
            pass
        g._database = None

def _query(db, sql, params=None):
    cur = db.cursor(dictionary=True)
    cur.execute(sql, params or ())
    return cur

def _add_column_if_missing(cur, table, column, col_type):
    """Add a column if it doesn't exist in the table."""
    try:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")
    except mysql.connector.Error:
        pass  # column already exists

def _get_margen(db):
    row = _query(db, "SELECT setting_value FROM settings WHERE setting_key = 'margen_pct'").fetchone()
    if row and row['setting_value'] is not None:
        try:
            return float(row['setting_value'])
        except ValueError:
            return 30.0
    return 30.0

def _get_costo_envio(db):
    row = _query(db, "SELECT setting_value FROM settings WHERE setting_key = 'costo_envio'").fetchone()
    if row and row['setting_value'] is not None:
        try:
            return int(float(row['setting_value']))
        except (ValueError, TypeError):
            return 3990
    return 3990

def _get_incluir_envio(db):
    row = _query(db, "SELECT setting_value FROM settings WHERE setting_key = 'incluir_envio_en_precio'").fetchone()
    if row and row['setting_value'] is not None:
        return str(row['setting_value']).strip() in ('1', 'true', 'True')
    return False

def set_setting(db, key, value):
    """Insert or update a key-value pair in the settings table."""
    cur = db.cursor()
    try:
        cur.execute('''
            INSERT INTO settings (setting_key, setting_value) 
            VALUES (%s, %s) 
            ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value)
        ''', [key, str(value)])
        db.commit()
    finally:
        cur.close()

def rebuild_storefront_cache(db):
    '''Materialize heavy joins into the products table directly for 0% CPU on storefront.'''
    factor = 1 + _get_margen(db) / 100.0
    costo_envio = _get_costo_envio(db) if _get_incluir_envio(db) else 0
    cur = db.cursor()
    
    # Storefront only needs `imagen` and `aromas`. It used to JOIN, but we cache it here.
    cur.execute('''
        UPDATE products p
        LEFT JOIN cosmetic_products cp ON cp.sku = p.sku
        LEFT JOIN multimarca_matches mmk ON mmk.sku_wholesale = p.sku
        LEFT JOIN multimarca_products mp ON mp.sku = mmk.sku_mm
        LEFT JOIN silk_matches smk ON smk.sku_wholesale = p.sku
        LEFT JOIN silk_products sp ON sp.sku = smk.sku_silk
        SET p.imagen = COALESCE(NULLIF(cp.imagen, ''), NULLIF(mp.imagen, ''), NULLIF(sp.imagen, '')),
            p.aromas = COALESCE(NULLIF(cp.aromas, ''), NULLIF(mp.aromas, ''), NULLIF(sp.aromas, ''), p.aromas)
    ''')
    
    # Pre-calculate prices (wholesale * margin + shipping_cost if free shipping mode is active)
    cur.execute('''
        UPDATE products p
        JOIN (SELECT sku, MAX(import_date) AS max_date FROM prices GROUP BY sku) latest ON latest.sku = p.sku
        JOIN prices pr ON pr.sku = latest.sku AND pr.import_date = latest.max_date
        SET p.precio_mayorista = pr.precio,
            p.precio_venta = (ROUND((pr.precio * %s + %s + 10) / 1000) * 1000 - 10)
    ''', [factor, costo_envio])

    # Synchronize views count from product_views
    try:
        cur.execute('''
            UPDATE products p
            LEFT JOIN product_views pv ON pv.sku = p.sku
            SET p.views_count = COALESCE(pv.views_count, 0)
        ''')
    except Exception:
        pass

    # Aggregate sales units from non-canceled orders
    try:
        cur.execute("SELECT items_json FROM orders WHERE status != 'cancelado'")
        orders_rows = cur.fetchall()
        sku_sales = {}
        for row in orders_rows:
            raw = row[0] if isinstance(row, (tuple, list)) else (row.get('items_json') if isinstance(row, dict) else None)
            if not raw:
                continue
            try:
                items = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(items, list):
                    for it in items:
                        sku = it.get('sku')
                        if sku and not str(sku).startswith('REW-'):
                            qty = int(it.get('qty') or 1)
                            sku_sales[sku] = sku_sales.get(sku, 0) + qty
            except Exception:
                pass

        cur.execute("UPDATE products SET sales_count = 0")
        if sku_sales:
            for s_sku, s_qty in sku_sales.items():
                cur.execute("UPDATE products SET sales_count = %s WHERE sku = %s", [s_qty, s_sku])
    except Exception:
        pass

    # Materialize commercial popularity score = (sales * 20) + views
    try:
        cur.execute('''
            UPDATE products
            SET popularity_score = (COALESCE(sales_count, 0) * 20) + COALESCE(views_count, 0)
        ''')
    except Exception:
        pass

    db.commit()
    cur.close()

    # Auto-populate missing olfactory families from aromas, descriptions, and curated signatures
    try:
        from .olfactory import backfill_missing_aroma_families
        backfill_missing_aroma_families(db, online_lookup=False)
    except Exception:
        pass

def init_db():
    db = get_db()
    cur = db.cursor()
    cur.execute('''
        CREATE TABLE IF NOT EXISTS products (
            sku VARCHAR(50) PRIMARY KEY,
            nombre TEXT,
            linea VARCHAR(100),
            ean VARCHAR(50),
            genero VARCHAR(50),
            formato VARCHAR(50)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    _add_column_if_missing(cur, 'products', 'stock', 'INT DEFAULT 0')
    _add_column_if_missing(cur, 'products', 'is_active', 'TINYINT(1) DEFAULT 0')
    _add_column_if_missing(cur, 'products', 'aroma_family', 'VARCHAR(50) DEFAULT NULL')
    _add_column_if_missing(cur, 'products', 'imagen', 'TEXT')
    _add_column_if_missing(cur, 'products', 'aromas', 'TEXT')
    _add_column_if_missing(cur, 'products', 'precio_mayorista', 'INT')
    _add_column_if_missing(cur, 'products', 'precio_venta', 'INT')
    _add_column_if_missing(cur, 'products', 'shopify_variant_id', 'VARCHAR(50) DEFAULT NULL')
    _add_column_if_missing(cur, 'products', 'shopify_product_id', 'VARCHAR(50) DEFAULT NULL')
    _add_column_if_missing(cur, 'products', 'shopify_synced_at', 'DATETIME DEFAULT NULL')
    _add_column_if_missing(cur, 'products', 'en_cyber', 'TINYINT(1) NOT NULL DEFAULT 0')
    _add_column_if_missing(cur, 'products', 'descuento_cyber_pct', 'INT NOT NULL DEFAULT 0')
    _add_column_if_missing(cur, 'products', 'en_navidad', 'TINYINT(1) NOT NULL DEFAULT 0')
    _add_column_if_missing(cur, 'products', 'descuento_navidad_pct', 'INT NOT NULL DEFAULT 0')
    _add_column_if_missing(cur, 'products', 'views_count', 'INT NOT NULL DEFAULT 0')
    _add_column_if_missing(cur, 'products', 'sales_count', 'INT NOT NULL DEFAULT 0')
    _add_column_if_missing(cur, 'products', 'popularity_score', 'INT NOT NULL DEFAULT 0')
    try:
        cur.execute('ALTER TABLE products ADD INDEX idx_cyber (en_cyber)')
    except Exception:
        pass
    try:
        cur.execute('ALTER TABLE products ADD INDEX idx_navidad (en_navidad)')
    except Exception:
        pass
    try:
        cur.execute('ALTER TABLE products ADD INDEX idx_active_stock (is_active, stock)')
    except Exception:
        pass
    try:
        cur.execute('ALTER TABLE products ADD INDEX idx_popularity (popularity_score DESC, views_count DESC)')
    except Exception:
        pass
    try:
        cur.execute('ALTER TABLE products ADD INDEX idx_linea (linea)')
    except Exception:
        pass
    try:
        cur.execute('ALTER TABLE products ADD INDEX idx_active_stock_gen (is_active, stock, genero)')
    except Exception:
        pass
    try:
        cur.execute('ALTER TABLE products ADD INDEX idx_active_stock_price (is_active, stock, precio_venta)')
    except Exception:
        pass
    try:
        cur.execute('ALTER TABLE products ADD INDEX idx_active_stock_fam (is_active, stock, aroma_family)')
    except Exception:
        pass
    cur.execute('''
        CREATE TABLE IF NOT EXISTS prices (
            id INT AUTO_INCREMENT PRIMARY KEY,
            sku VARCHAR(50) NOT NULL,
            import_date DATE NOT NULL,
            precio INT NOT NULL,
            FOREIGN KEY (sku) REFERENCES products(sku)
        ) ENGINE=InnoDB
    ''')
    cur.execute('''
        CREATE TABLE IF NOT EXISTS imports (
            id INT AUTO_INCREMENT PRIMARY KEY,
            filename TEXT,
            import_date DATE UNIQUE,
            product_count INT
        ) ENGINE=InnoDB
    ''')
    cur.execute('''
        CREATE TABLE IF NOT EXISTS cosmetic_products (
            sku VARCHAR(50) PRIMARY KEY,
            nombre TEXT,
            precio_retail INT,
            precio_ref INT,
            imagen TEXT,
            url TEXT,
            body_html LONGTEXT,
            aromas TEXT,
            last_synced TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    _add_column_if_missing(cur, 'cosmetic_products', 'body_html', 'LONGTEXT')
    _add_column_if_missing(cur, 'cosmetic_products', 'aromas', 'TEXT')
    cur.execute('''
        CREATE TABLE IF NOT EXISTS silk_products (
            sku VARCHAR(50) PRIMARY KEY,
            nombre TEXT,
            precio_retail INT,
            precio_ref INT,
            imagen TEXT,
            url TEXT,
            body_html LONGTEXT,
            last_synced TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    _add_column_if_missing(cur, 'silk_products', 'body_html', 'LONGTEXT')
    _add_column_if_missing(cur, 'silk_products', 'aromas', 'TEXT')
    cur.execute('''
        CREATE TABLE IF NOT EXISTS silk_matches (
            sku_wholesale VARCHAR(50) PRIMARY KEY,
            sku_silk VARCHAR(50),
            confidence FLOAT
        ) ENGINE=InnoDB
    ''')
    cur.execute('''
        CREATE TABLE IF NOT EXISTS multimarca_products (
            sku VARCHAR(50) PRIMARY KEY,
            nombre TEXT,
            precio_retail INT,
            precio_ref INT,
            imagen TEXT,
            url TEXT,
            body_html LONGTEXT,
            last_synced TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    _add_column_if_missing(cur, 'multimarca_products', 'body_html', 'LONGTEXT')
    _add_column_if_missing(cur, 'multimarca_products', 'aromas', 'TEXT')
    cur.execute('''
        CREATE TABLE IF NOT EXISTS multimarca_matches (
            sku_wholesale VARCHAR(50) PRIMARY KEY,
            sku_mm VARCHAR(50),
            confidence FLOAT
        ) ENGINE=InnoDB
    ''')
    cur.execute('''
        CREATE TABLE IF NOT EXISTS orders (
            id INT AUTO_INCREMENT PRIMARY KEY,
            link_token VARCHAR(32) NOT NULL,
            nombre VARCHAR(200) NOT NULL,
            telefono VARCHAR(50) NOT NULL,
            items_json LONGTEXT NOT NULL,
            total INT NOT NULL DEFAULT 0,
            status VARCHAR(20) DEFAULT 'nuevo',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_token (link_token),
            INDEX idx_status (status)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')
    _add_column_if_missing(cur, 'orders', 'customer_id', 'INT DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'puntos_ganados', 'INT DEFAULT 0')
    _add_column_if_missing(cur, 'orders', 'cupon_codigo', 'VARCHAR(50) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'descuento', 'INT NOT NULL DEFAULT 0')
    _add_column_if_missing(cur, 'orders', 'email', 'VARCHAR(191) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'shipping_courier', 'VARCHAR(50) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'shipping_tracking', 'VARCHAR(100) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'shipping_address', 'TEXT DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'shipping_commune', 'VARCHAR(100) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'dispatch_stage', "VARCHAR(30) DEFAULT 'recibido'")
    _add_column_if_missing(cur, 'orders', 'package_photo', 'TEXT DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'barcode_val', 'VARCHAR(100) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'payment_status', "VARCHAR(20) DEFAULT 'pendiente'")
    _add_column_if_missing(cur, 'orders', 'payment_method', "VARCHAR(30) DEFAULT 'whatsapp'")
    _add_column_if_missing(cur, 'orders', 'shopify_order_id', 'VARCHAR(64) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'shopify_order_number', 'VARCHAR(32) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'shopify_confirmation_number', 'VARCHAR(64) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'shopify_payment_id', 'VARCHAR(128) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'payment_gateway', 'VARCHAR(120) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'shopify_financial_status', 'VARCHAR(40) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'refund_status', 'VARCHAR(40) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'refund_amount', 'INT NOT NULL DEFAULT 0')
    _add_column_if_missing(cur, 'orders', 'fraud_risk', 'VARCHAR(20) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'fraud_message', 'VARCHAR(255) DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'shopify_transactions_json', 'LONGTEXT DEFAULT NULL')
    _add_column_if_missing(cur, 'orders', 'shopify_events_json', 'LONGTEXT DEFAULT NULL')
    try:
        cur.execute('ALTER TABLE orders ADD INDEX idx_orders_customer (customer_id)')
    except Exception:
        pass
    try:
        cur.execute('ALTER TABLE orders ADD INDEX idx_orders_payment_status (payment_status)')
    except Exception:
        pass
    try:
        cur.execute('ALTER TABLE orders ADD UNIQUE INDEX uq_orders_shopify_order_id (shopify_order_id)')
    except Exception:
        pass

    # Backfill idempotente para órdenes históricas (separar pagadas vs solicitudes pendientes por WhatsApp)
    try:
        cur.execute('''
            UPDATE orders
            SET payment_status = 'pagado',
                payment_method = 'shopify',
                shopify_order_id = REPLACE(link_token, 'SHOPIFY-', '')
            WHERE link_token LIKE 'SHOPIFY-%'
              AND (shopify_order_id IS NULL OR shopify_order_id = '')
              AND status != 'cancelado'
        ''')
        cur.execute('''
            UPDATE orders
            SET payment_status = 'pagado'
            WHERE status IN ('pagado', 'procesando', 'completado')
              AND (payment_status IS NULL OR payment_status = 'pendiente')
        ''')
        cur.execute('''
            UPDATE orders
            SET payment_status = CASE WHEN payment_status = 'reembolsado' THEN 'reembolsado' ELSE 'cancelado' END,
                dispatch_stage = 'cancelado'
            WHERE status = 'cancelado'
              AND (payment_status IS NULL OR payment_status NOT IN ('cancelado', 'reembolsado') OR dispatch_stage != 'cancelado')
        ''')
        cur.execute('''
            UPDATE orders
            SET payment_status = 'pendiente',
                dispatch_stage = 'pendiente_pago'
            WHERE status = 'nuevo'
              AND (payment_status IS NULL OR payment_status = 'pendiente')
              AND (dispatch_stage IS NULL OR dispatch_stage = 'recibido')
        ''')
    except Exception:
        pass

    cur.execute('''
        CREATE TABLE IF NOT EXISTS customers (
            id INT AUTO_INCREMENT PRIMARY KEY,
            email VARCHAR(191) NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            nombre VARCHAR(120) NOT NULL,
            telefono VARCHAR(50),
            puntos INT NOT NULL DEFAULT 0,
            is_active TINYINT(1) NOT NULL DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_customer_email (email)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS customer_points_history (
            id INT AUTO_INCREMENT PRIMARY KEY,
            customer_id INT NOT NULL,
            puntos INT NOT NULL,
            motivo VARCHAR(255) NOT NULL,
            order_id INT DEFAULT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_cph_customer (customer_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS rewards (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nombre VARCHAR(200) NOT NULL,
            descripcion TEXT,
            puntos_requeridos INT NOT NULL,
            imagen VARCHAR(500),
            stock INT NOT NULL DEFAULT 999,
            is_active TINYINT(1) NOT NULL DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_reward_active (is_active, puntos_requeridos)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS customer_reward_redemptions (
            id INT AUTO_INCREMENT PRIMARY KEY,
            customer_id INT NOT NULL,
            reward_id INT NOT NULL,
            puntos_gastados INT NOT NULL,
            codigo_canje VARCHAR(32) NOT NULL UNIQUE,
            estado VARCHAR(20) NOT NULL DEFAULT 'disponible',
            order_id INT DEFAULT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_crr_customer (customer_id, estado)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS coupons (
            id INT AUTO_INCREMENT PRIMARY KEY,
            codigo VARCHAR(50) NOT NULL UNIQUE,
            tipo VARCHAR(20) NOT NULL,
            valor INT NOT NULL,
            minimo_compra INT NOT NULL DEFAULT 0,
            limite_usos INT DEFAULT NULL,
            usos_actuales INT NOT NULL DEFAULT 0,
            customer_id INT DEFAULT NULL,
            valido_desde TIMESTAMP NULL DEFAULT NULL,
            valido_hasta TIMESTAMP NULL DEFAULT NULL,
            is_active TINYINT(1) NOT NULL DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_coupon_code (codigo, is_active),
            INDEX idx_coupon_cust (customer_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS coupon_usages (
            id INT AUTO_INCREMENT PRIMARY KEY,
            coupon_id INT NOT NULL,
            customer_id INT DEFAULT NULL,
            order_id INT DEFAULT NULL,
            descuento_aplicado INT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_cu_coupon (coupon_id),
            INDEX idx_cu_customer (customer_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS announcements (
            id INT AUTO_INCREMENT PRIMARY KEY,
            titulo VARCHAR(255) NOT NULL,
            badge VARCHAR(50) DEFAULT 'COMUNICADO',
            subtitulo VARCHAR(255),
            mensaje TEXT NOT NULL,
            cta_text VARCHAR(100),
            cta_url VARCHAR(255),
            segmento VARCHAR(50) DEFAULT 'todos',
            total_destinatarios INT DEFAULT 0,
            enviados_ok INT DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    _add_column_if_missing(cur, 'coupons', 'shopify_price_rule_id', 'VARCHAR(50) DEFAULT NULL')
    _add_column_if_missing(cur, 'coupons', 'shopify_discount_code_id', 'VARCHAR(50) DEFAULT NULL')
    _add_column_if_missing(cur, 'coupons', 'es_privado', 'TINYINT(1) NOT NULL DEFAULT 0')
    _add_column_if_missing(cur, 'coupons', 'solo_registrados', 'TINYINT(1) NOT NULL DEFAULT 0')
    _add_column_if_missing(cur, 'customers', 'shopify_customer_id', 'VARCHAR(50) DEFAULT NULL')
    _add_column_if_missing(cur, 'customers', 'terminos_aceptados_at', 'DATETIME DEFAULT NULL')

    try:
        cur.execute('SELECT COUNT(*) FROM coupons')
        if cur.fetchone()[0] == 0:
            cur.execute('''
                INSERT INTO coupons (codigo, tipo, valor, minimo_compra, limite_usos, is_active)
                VALUES (%s, %s, %s, %s, %s, 1)
            ''', ('CYBERSIYASH', 'porcentaje', 15, 30000, 500))
    except Exception:
        pass

    try:
        cur.execute('SELECT COUNT(*) FROM rewards')
        if cur.fetchone()[0] == 0:
            initial_rewards = [
                ("Decant de Lujo 5ml (Perfume Árabe)", "Muestra exclusiva en atomizador de vidrio.", 200, "/static/img/LogoSiyash-01-t.png", 100),
                ("Envío Gratis a todo Chile", "Cupón válido para despacho sin costo en tu próxima compra.", 350, "/static/img/LogoSiyash-01-t.png", 500),
                ("Miniatura Colección 10ml", "Formato viaje de alta concentración.", 600, "/static/img/LogoSiyash-01-t.png", 50),
                ("Perfume Árabe 100ml Full Size", "Frasco completo a elección del catálogo Club Siyash.", 1500, "/static/img/LogoSiyash-01-t.png", 20),
            ]
            cur.executemany(
                '''INSERT INTO rewards (nombre, descripcion, puntos_requeridos, imagen, stock, is_active)
                   VALUES (%s, %s, %s, %s, %s, 1)''',
                initial_rewards
            )
    except Exception:
        pass

    try:
        cur.execute('''SELECT COUNT(*) FROM (
            SELECT sku, import_date, COUNT(*) as cnt FROM prices
            GROUP BY sku, import_date HAVING cnt > 1
        ) dupes''')
        dupes = cur.fetchone()[0]
    except Exception:
        dupes = 0

    if dupes > 0:
        autocommit = db.autocommit
        db.autocommit = False
        try:
            cur.execute('''CREATE TABLE prices_dedup LIKE prices''')
            cur.execute('''ALTER TABLE prices_dedup ADD UNIQUE INDEX unique_sku_date (sku, import_date)''')
            cur.execute('''INSERT IGNORE INTO prices_dedup (sku, import_date, precio)
                           SELECT sku, import_date, MAX(precio) FROM prices
                           GROUP BY sku, import_date''')
            cur.execute('''RENAME TABLE prices TO prices_old, prices_dedup TO prices''')
            cur.execute('''DROP TABLE prices_old''')
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.autocommit = autocommit
    else:
        try:
            cur.execute('''ALTER TABLE prices ADD UNIQUE INDEX unique_sku_date (sku, import_date)''')
        except Exception:
            pass

    cur.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INT AUTO_INCREMENT PRIMARY KEY,
            username VARCHAR(50) UNIQUE NOT NULL,
            password_hash VARCHAR(255) NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    _add_column_if_missing(cur, 'users', 'full_name', 'VARCHAR(150) DEFAULT NULL')
    _add_column_if_missing(cur, 'users', 'email', 'VARCHAR(200) DEFAULT NULL')
    _add_column_if_missing(cur, 'users', 'role', "VARCHAR(30) NOT NULL DEFAULT 'admin'")
    _add_column_if_missing(cur, 'users', 'is_active', 'TINYINT(1) NOT NULL DEFAULT 1')
    _add_column_if_missing(cur, 'users', 'last_login_at', 'TIMESTAMP NULL DEFAULT NULL')
    _add_column_if_missing(cur, 'users', 'last_login_ip', 'VARCHAR(64) DEFAULT NULL')
    _add_column_if_missing(cur, 'users', 'created_by', 'VARCHAR(50) DEFAULT NULL')

    admin_pass = os.environ.get('ADMIN_PASSWORD', 'admin123')
    cur.execute('SELECT COUNT(*) as cnt FROM users')
    if cur.fetchone()[0] == 0:
        cur.execute(
            '''INSERT INTO users (username, password_hash, full_name, role, is_active, created_by)
               VALUES (%s, %s, %s, 'superadmin', 1, 'system')''',
            ['admin', generate_password_hash(admin_pass), 'Administrador Principal']
        )
    else:
        if os.environ.get('RESET_ADMIN_PASSWORD') == '1':
            cur.execute(
                'UPDATE users SET password_hash = %s WHERE username = %s',
                [generate_password_hash(admin_pass), 'admin']
            )
        try:
            cur.execute("SELECT COUNT(*) FROM users WHERE role = 'superadmin'")
            if cur.fetchone()[0] == 0:
                cur.execute(
                    """UPDATE users
                       SET role = 'superadmin'
                       WHERE username = 'admin'
                         AND (role IS NULL OR role = '' OR role = 'admin')"""
                )
        except Exception:
            pass

    cur.execute('''
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INT AUTO_INCREMENT PRIMARY KEY,
            category VARCHAR(30) NOT NULL,
            severity VARCHAR(20) NOT NULL DEFAULT 'info',
            action VARCHAR(100) NOT NULL,
            actor_type VARCHAR(20) NOT NULL DEFAULT 'system',
            actor_id INT DEFAULT NULL,
            actor_name VARCHAR(150) DEFAULT NULL,
            target VARCHAR(150) DEFAULT NULL,
            ip_address VARCHAR(64) DEFAULT NULL,
            user_agent VARCHAR(255) DEFAULT NULL,
            method VARCHAR(10) DEFAULT NULL,
            path VARCHAR(255) DEFAULT NULL,
            details TEXT DEFAULT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_al_cat_created (category, created_at),
            INDEX idx_al_sev_created (severity, created_at),
            INDEX idx_al_actor (actor_type, actor_name),
            INDEX idx_al_ip_action (ip_address, action, created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS product_views (
            sku VARCHAR(50) PRIMARY KEY,
            views_count INT NOT NULL DEFAULT 1,
            last_viewed TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            INDEX idx_pv_count (views_count DESC)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS settings (
            setting_key VARCHAR(50) PRIMARY KEY,
            setting_value TEXT
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    try:
        cur.execute("SELECT COUNT(*) FROM settings WHERE setting_key = 'cyber_mode_active'")
        if cur.fetchone()[0] == 0:
            cur.execute("INSERT INTO settings (setting_key, setting_value) VALUES ('cyber_mode_active', '0')")
        
        cur.execute("SELECT COUNT(*) FROM settings WHERE setting_key = 'costo_envio'")
        if cur.fetchone()[0] == 0:
            cur.execute("INSERT INTO settings (setting_key, setting_value) VALUES ('costo_envio', '3990')")

        cur.execute("SELECT COUNT(*) FROM settings WHERE setting_key = 'incluir_envio_en_precio'")
        if cur.fetchone()[0] == 0:
            cur.execute("INSERT INTO settings (setting_key, setting_value) VALUES ('incluir_envio_en_precio', '0')")

        cur.execute("INSERT IGNORE INTO settings (setting_key, setting_value) VALUES ('navidad_mode_active', '0')")
        cur.execute("INSERT IGNORE INTO settings (setting_key, setting_value) VALUES ('navidad_snow_enabled', '1')")

        # One-time migration: hide La UnionRP code SIYASHXNRP from public profile & require registered user
        cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'migration_siyashxnrp_private_v1'")
        if not cur.fetchone():
            cur.execute(
                "UPDATE coupons SET es_privado = 1, solo_registrados = 1 WHERE UPPER(codigo) = %s",
                ['SIYASHXNRP'],
            )
            cur.execute(
                "INSERT INTO settings (setting_key, setting_value) VALUES ('migration_siyashxnrp_private_v1', '1') "
                "ON DUPLICATE KEY UPDATE setting_value = '1'"
            )
    except Exception:
        pass

    cur.execute('''
        CREATE TABLE IF NOT EXISTS review_invites (
            id INT AUTO_INCREMENT PRIMARY KEY,
            token VARCHAR(64) NOT NULL UNIQUE,
            nombre_sugerido VARCHAR(200) DEFAULT NULL,
            email_sugerido VARCHAR(200) DEFAULT NULL,
            telefono_sugerido VARCHAR(50) DEFAULT NULL,
            product_sku VARCHAR(100) DEFAULT NULL,
            product_nombre VARCHAR(255) DEFAULT NULL,
            order_id INT DEFAULT NULL,
            max_uses INT NOT NULL DEFAULT 1,
            uses_count INT NOT NULL DEFAULT 0,
            is_active TINYINT(1) NOT NULL DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_ri_token (token, is_active)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS reviews (
            id INT AUTO_INCREMENT PRIMARY KEY,
            customer_id INT DEFAULT NULL,
            invite_id INT DEFAULT NULL,
            order_id INT DEFAULT NULL,
            product_sku VARCHAR(100) DEFAULT NULL,
            product_nombre VARCHAR(255) DEFAULT NULL,
            autor_nombre VARCHAR(200) NOT NULL,
            autor_ciudad VARCHAR(120) DEFAULT NULL,
            autor_email VARCHAR(200) DEFAULT NULL,
            rating TINYINT NOT NULL,
            titulo VARCHAR(200) DEFAULT NULL,
            comentario TEXT NOT NULL,
            is_verified TINYINT(1) NOT NULL DEFAULT 0,
            is_visible TINYINT(1) NOT NULL DEFAULT 1,
            source VARCHAR(30) NOT NULL DEFAULT 'registrado',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_rev_visible_created (is_visible, created_at),
            INDEX idx_rev_sku_visible (product_sku, is_visible),
            INDEX idx_rev_customer (customer_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    ''')

    cur.close()
    rebuild_storefront_cache(db)
    db.close()
