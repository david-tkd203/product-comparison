import re
import json
import pandas as pd
import unicodedata
from functools import wraps
from flask import session, flash, redirect, url_for

# Define HEADER_ROW config used in parsing
HEADER_ROW = 6

DEFAULT_SETTINGS = {'margen_pct': '30'}

# Gender values in the wholesale XLSX are messy
GENERO_FEMALE = ('mujer', 'femen', 'dama', 'female', 'women', 'señora', 'senora')
GENERO_MALE = ('hombre', 'mascul', 'caball', 'male', 'men', 'señor', 'senor', 'él', 'el hombre')

def _norm_genero(g):
    if not g:
        return 'Unisex'
    g = str(g).strip().lower()
    if any(k in g for k in GENERO_FEMALE):
        return 'Mujer'
    if any(k in g for k in GENERO_MALE):
        return 'Hombre'
    return 'Unisex'

def _genero_sql_conds(genero_norm):
    """Parametrized LIKE conditions matching raw genero values to a normalized bucket."""
    if genero_norm == 'Mujer':
        pats = [f'%{k}%' for k in GENERO_FEMALE]
    elif genero_norm == 'Hombre':
        pats = [f'%{k}%' for k in GENERO_MALE]
    else:
        return [], []
    conds = ['LOWER(p.genero) LIKE %s'] * len(pats)
    return conds, pats

def require_login(f):
    """Decorator to protect admin routes."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Iniciá sesión para continuar', 'error')
            return redirect(url_for('admin.login'))

        db_check = None
        cur = None
        try:
            from .db import get_db_direct
            db_check = get_db_direct()
        except Exception:
            db_check = None

        if db_check is not None:
            try:
                cur = db_check.cursor(dictionary=True)
                cur.execute(
                    'SELECT id, username, is_active, role FROM users WHERE id = %s LIMIT 1',
                    [session['user_id']],
                )
                row = cur.fetchone()
                is_deleted = row is None
                is_suspended = (
                    isinstance(row, dict)
                    and row.get('is_active') is not None
                    and int(row['is_active']) == 0
                )
                if is_deleted or is_suspended:
                    revoked_id = session.get('user_id')
                    revoked_user = session.get('username') or (row.get('username') if isinstance(row, dict) else '') or ''
                    reason = (
                        f'Sesión revocada para administrador eliminado (id={revoked_id})'
                        if is_deleted else
                        f'Sesión revocada para administrador suspendido ({revoked_user})'
                    )
                    session.pop('user_id', None)
                    session.pop('username', None)
                    session.pop('user_role', None)
                    try:
                        from .audit import log_event
                        log_event(
                            category='mitigacion',
                            action='mitigation.admin_session_revoked',
                            details=reason,
                            severity='warning',
                            actor_type='admin',
                            actor_id=revoked_id,
                            actor_name=revoked_user or None,
                            target=f'admin:{revoked_user}' if revoked_user else f'admin_id:{revoked_id}',
                        )
                    except Exception:
                        pass
                    flash('Tu sesión de administrador ya no es válida.', 'error')
                    return redirect(url_for('admin.login'))
                if isinstance(row, dict):
                    session['user_role'] = row.get('role') or 'admin'
            except Exception:
                pass
            finally:
                if cur is not None:
                    try:
                        cur.close()
                    except Exception:
                        pass
                try:
                    db_check.close()
                except Exception:
                    pass

        return f(*args, **kwargs)
    return decorated

def parse_excel(filepath):
    df = pd.read_excel(filepath, engine='openpyxl', header=None)

    if df.empty or len(df) == 0:
        raise ValueError('El archivo Excel est\u00e1 completamente vac\u00edo.')

    # Lista ampliada de palabras clave y sin\u00f3nimos de columnas esenciales
    KEYWORD_GROUPS = [
        ['sku', 'codigo', 'code', 'cod', 'id', 'referencia', 'ref'],
        ['nombre', 'name', 'producto', 'product', 'descripcion', 'titulo', 'item'],
        ['precio', 'price', 'costo', 'valor', 'neto', 'mayorista', 'importe'],
        ['linea', 'marca', 'brand', 'marcas', 'line']
    ]

    best_row = 0
    best_score = 0
    # Escanear hasta las primeras 25 filas para detectar la fila de encabezados
    max_scan = min(25, len(df))
    for r in range(max_scan):
        row_vals = [
            unicodedata.normalize('NFKD', str(v).strip().lower())
            .encode('ASCII', 'ignore').decode('utf-8')
            for v in df.iloc[r].tolist() if pd.notna(v) and str(v).strip()
        ]
        row_text = ' '.join(row_vals)
        
        # Puntaje basado en cu\u00e1ntos grupos de columnas requeridas est\u00e1n presentes en la fila
        score = sum(1 for group in KEYWORD_GROUPS if any(kw in row_text for kw in group))
        if score > best_score:
            best_score = score
            best_row = r

    # Si ninguna fila coincidi\u00f3, usar la fila 0 como fallback
    if best_score == 0:
        best_row = 0

    headers = [str(h).strip() if pd.notna(h) else f"col_{idx}" for idx, h in enumerate(df.iloc[best_row].tolist())]
    data = df.iloc[best_row + 1:].copy()
    data.columns = headers

    def _norm(s):
        s = str(s).strip()
        s = unicodedata.normalize('NFKD', s)
        s = s.lower()
        s = ''.join(c for c in s if not unicodedata.combining(c))
        s = s.replace('\ufffd', '')
        return re.sub(r'[^a-z0-9 ]', '', s)
    data.columns = [_norm(c) for c in data.columns]

    # Columnas estrictamente obligatorias para poder crear y cotizar el producto
    REQUIRED_ALIASES = {
        'sku':     ['sku', 'codigo', 'code', 'cod', 'id', 'referencia', 'ref', 'reference'],
        'nombre':  ['nombre', 'name', 'producto', 'product', 'descripcion', 'description', 'desc', 'titulo', 'title', 'item'],
        'precio':  ['precio', 'price', 'precio mayorista', 'costo', 'cost', 'valor', 'precio unitario',
                     'p mayorista', 'precio_mayorista', 'p unitario', 'p neto', 'neto', 'importe',
                     'total', 'valorneto', 'precioneto'],
    }

    # Columnas opcionales (si la planilla no las trae, se infieren o se dejan limpias por defecto)
    OPTIONAL_ALIASES = {
        'linea':   ['linea', 'marca', 'brand', 'marcas', 'line'],
        'ean':     ['ean', 'upc', 'barcode', 'codigo de barras', 'codbarra', 'cod barras', 'gtin', 'codigobarras'],
        'genero':  ['genero', 'gender', 'sexo', 'gener', 'gnero'],
        'formato': ['formato', 'format', 'presentacion', 'tamano', 'tamanio', 'tam', 'tipo', 'talla', 'size', 'volumen', 'ml'],
    }

    rename_map = {}
    found = set()
    for target, aliases in REQUIRED_ALIASES.items():
        for col in data.columns:
            if col in aliases or any(a in col for a in aliases):
                rename_map[col] = target
                found.add(target)
                break

    for target, aliases in OPTIONAL_ALIASES.items():
        for col in data.columns:
            if col not in rename_map and (col in aliases or any(a in col for a in aliases)):
                rename_map[col] = target
                found.add(target)
                break

    missing = set(REQUIRED_ALIASES.keys()) - found
    if missing:
        missing_names = ', '.join(sorted(missing))
        detected_names = ', '.join(data.columns.tolist())
        raise ValueError(
            f'No se encontraron las columnas minimas obligatorias: {missing_names}. '
            f'Columnas detectadas en el Excel: {detected_names}. '
            f'El archivo debe contener al menos: SKU (o Codigo), Nombre (o Producto) y Precio.'
        )

    data = data.rename(columns=rename_map)

    # Inicializar columnas opcionales que falten
    for opt in ['linea', 'ean', 'genero', 'formato']:
        if opt not in data.columns:
            data[opt] = ''

    # Limpieza y saneamiento robusto de SKU
    data = data.dropna(subset=['sku'])
    data['sku'] = data['sku'].astype(str).str.strip()
    data = data[data['sku'].str.len() > 0]
    data = data[data['sku'].str.lower() != 'nan']

    # Saneamiento de precio: soporta strings como "$25.990", " 25,990 ", "25990.0", etc.
    def _clean_price(val):
        if pd.isna(val):
            return 0
        val_str = str(val).strip()
        val_str = re.sub(r'[^0-9.,]', '', val_str)
        if not val_str:
            return 0
        if '.' in val_str and ',' in val_str:
            val_str = val_str.replace('.', '').replace(',', '.')
        elif '.' in val_str and len(val_str.split('.')[-1]) == 3:
            val_str = val_str.replace('.', '')
        elif ',' in val_str:
            val_str = val_str.replace(',', '.')
        try:
            return int(round(float(val_str)))
        except Exception:
            return 0

    data['precio'] = data['precio'].apply(_clean_price)

    # Inferencia de Marca / Linea si venia vacia
    def _infer_linea(row):
        cur_l = str(row['linea']).strip()
        if cur_l and cur_l.lower() != 'nan':
            return cur_l
        name = str(row['nombre']).strip()
        if name:
            return name.split()[0].upper()
        return 'Siyash'

    data['linea'] = data.apply(_infer_linea, axis=1)

    for col in ['nombre', 'linea', 'ean', 'genero', 'formato']:
        data[col] = data[col].fillna('').astype(str).str.strip()

    data = data[['linea', 'nombre', 'sku', 'ean', 'genero', 'formato', 'precio']]
    return data

from .olfactory import (
    AROMA_FAMILIES,
    _classify_family,
    _parse_notas_list,
    _extract_aromas_for_table as _extract_aromas,
    infer_aroma_family,
    backfill_missing_aroma_families,
)

def _paginate(sql, params, page, per_page):
    page = max(1, page)
    offset = (page - 1) * per_page
    data_sql = f'{sql} LIMIT %s OFFSET %s'
    data_params = list(params) + [per_page, offset]
    return data_sql, data_params, page, per_page, offset
