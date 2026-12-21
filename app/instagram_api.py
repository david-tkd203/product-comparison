import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

IG_API_VERSION = 'v22.0'
IG_PUBLISH_DIR = os.path.abspath(os.path.join('uploads', 'ig_publish'))
IG_MAX_IMAGE_BYTES = 8 * 1024 * 1024  # Meta Instagram API limit: 8 MB JPEG
IG_FILENAME_RE = re.compile(r'^[a-f0-9]{32}\.jpg\Z')
_SAFE_GRAPH_ID_RE = re.compile(r'^[A-Za-z0-9_.-]+$')

_IG_SETTING_KEYS = (
    'ig_access_token',
    'ig_account_id',
    'ig_username',
    'ig_api_mode',
)


def _load_ig_settings(db=None):
    own_conn = False
    conn = db
    cur = None
    try:
        if conn is None:
            from .db import get_db_direct
            conn = get_db_direct()
            own_conn = True
        if conn is None:
            return {}
        cur = conn.cursor(dictionary=True)
        placeholders = ','.join(['%s'] * len(_IG_SETTING_KEYS))
        cur.execute(
            f"SELECT setting_key, setting_value FROM settings WHERE setting_key IN ({placeholders})",
            list(_IG_SETTING_KEYS),
        )
        rows = cur.fetchall() or []
        return {
            r['setting_key']: (r.get('setting_value') or '').strip()
            for r in rows
            if isinstance(r, dict) and r.get('setting_key')
        }
    except Exception:
        return {}
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        if own_conn and conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def get_instagram_config(db=None):
    db_cfg = _load_ig_settings(db=db)
    token = db_cfg.get('ig_access_token') or os.environ.get('IG_ACCESS_TOKEN', '').strip()
    account_id = db_cfg.get('ig_account_id') or os.environ.get('IG_ACCOUNT_ID', '').strip()
    username = db_cfg.get('ig_username') or os.environ.get('IG_USERNAME', '').strip() or 'siyash.cl'
    mode = (db_cfg.get('ig_api_mode') or os.environ.get('IG_API_MODE', 'auto')).strip().lower()
    if mode not in ('auto', 'instagram_login', 'facebook_login'):
        mode = 'auto'
    return {
        'access_token': token,
        'account_id': account_id,
        'username': username.lstrip('@'),
        'api_mode': mode,
    }


def get_instagram_status(db=None):
    """Safe, token-free status summary for templates and JSON responses."""
    cfg = get_instagram_config(db=db)
    return {
        'configured': bool(cfg['access_token'] and cfg['account_id']),
        'has_token': bool(cfg['access_token']),
        'account_id': cfg['account_id'],
        'username': cfg['username'] or 'siyash.cl',
        'api_mode': cfg['api_mode'],
    }


def _resolve_api_base(token, mode='auto'):
    t = (token or '').strip()
    if mode == 'instagram_login':
        return f"https://graph.instagram.com/{IG_API_VERSION}", 'instagram_login'
    if mode == 'facebook_login':
        return f"https://graph.facebook.com/{IG_API_VERSION}", 'facebook_login'
    # Auto-detect by Meta token prefix: IGAA/IGQV -> Instagram Login API; EAA -> Facebook Graph API
    if t.startswith('IG'):
        return f"https://graph.instagram.com/{IG_API_VERSION}", 'instagram_login'
    return f"https://graph.facebook.com/{IG_API_VERSION}", 'facebook_login'


def _graph_request(url, method='GET', form_data=None, timeout=15):
    """Execute a request against Meta Graph API and return (ok, status_code, data_dict, error_msg)."""
    headers = {'User-Agent': 'SiyashPerfumeria/1.0'}
    data_bytes = None
    if form_data is not None:
        data_bytes = urllib.parse.urlencode(form_data).encode('utf-8')
        headers['Content-Type'] = 'application/x-www-form-urlencoded'

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(524288).decode('utf-8', errors='replace')
            parsed = json.loads(raw) if raw else {}
            return True, resp.status, parsed, None
    except urllib.error.HTTPError as e:
        raw = ''
        try:
            raw = e.read(524288).decode('utf-8', errors='replace')
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {}
        err_obj = parsed.get('error') if isinstance(parsed, dict) else None
        if isinstance(err_obj, dict):
            msg = err_obj.get('error_user_msg') or err_obj.get('message') or f"HTTP {e.code}"
            code = err_obj.get('code')
            if code:
                msg = f"{msg} (código Meta {code})"
        else:
            msg = f"HTTP {e.code}: {raw[:200]}"
        return False, e.code, parsed, msg
    except Exception as e:
        return False, 0, {}, f"Error de conexión con Meta API: {e}"


def verify_and_discover_account(token, account_id='', mode='auto'):
    """
    Validate a Meta / Instagram Access Token and auto-discover the numeric IG Business Account ID
    and @username if `account_id` was not manually provided.
    Returns (ok: bool, info_dict, error_msg_or_None).
    """
    token = (token or '').strip()
    account_id = (account_id or '').strip()
    if not token:
        return False, {}, 'Debes ingresar el Access Token de Meta/Instagram.'
    if any(c.isspace() for c in token):
        return False, {}, 'El Access Token no debe contener espacios ni saltos de línea.'
    if account_id and not account_id.isdigit():
        return False, {}, 'El Instagram Account ID debe ser numérico (o déjalo vacío para auto-detectarlo).'

    base_url, resolved_mode = _resolve_api_base(token, mode)

    if resolved_mode == 'instagram_login':
        q = urllib.parse.urlencode({
            'fields': 'user_id,id,username,account_type',
            'access_token': token,
        })
        ok, _st, data, err = _graph_request(f"{base_url}/me?{q}")
        if not ok:
            return False, {}, f"Token inválido o sin permisos en Instagram API: {err}"
        discovered_id = str(data.get('user_id') or data.get('id') or account_id).strip()
        username = str(data.get('username') or 'siyash.cl').strip().lstrip('@')
        if not discovered_id:
            return False, {}, 'Meta respondió correctamente, pero no entregó el ID de usuario de Instagram.'
        return True, {
            'account_id': discovered_id,
            'username': username,
            'api_mode': 'instagram_login',
            'account_type': data.get('account_type') or 'BUSINESS',
        }, None

    # Facebook Graph API mode (graph.facebook.com)
    if account_id:
        q = urllib.parse.urlencode({'fields': 'id,username,name', 'access_token': token})
        ok, _st, data, err = _graph_request(f"{base_url}/{account_id}?{q}")
        if not ok:
            return False, {}, f"No se pudo verificar la cuenta IG #{account_id} en Meta: {err}"
        return True, {
            'account_id': str(data.get('id') or account_id),
            'username': str(data.get('username') or data.get('name') or 'siyash.cl').strip().lstrip('@'),
            'api_mode': 'facebook_login',
        }, None

    # Auto-discover linked Instagram Business Account from Facebook Pages
    q = urllib.parse.urlencode({
        'fields': 'id,name,instagram_business_account{id,username}',
        'access_token': token,
    })
    ok, _st, data, err = _graph_request(f"{base_url}/me/accounts?{q}")
    if not ok:
        return False, {}, f"No se pudieron consultar tus páginas en Meta Graph API: {err}"

    pages = data.get('data') or []
    linked = []
    for pg in pages:
        ig = pg.get('instagram_business_account')
        if isinstance(ig, dict) and ig.get('id'):
            linked.append({
                'account_id': str(ig['id']),
                'username': str(ig.get('username') or pg.get('name') or 'siyash.cl').strip().lstrip('@'),
            })
    if not linked:
        return False, {}, (
            'El token es válido, pero ninguna Página de Facebook tiene una cuenta de Instagram Profesional vinculada. '
            'Vincula @siyash.cl a tu Página en Meta Business Suite o usa un token de "Instagram API with Instagram Login".'
        )
    # Prefer siyash.cl if multiple accounts exist
    chosen = next((x for x in linked if 'siyash' in x['username'].lower()), linked[0])
    chosen['api_mode'] = 'facebook_login'
    return True, chosen, None


def cleanup_old_ig_images(max_age_seconds=7200):
    """Remove temporary published JPEGs older than 2 hours so disk stays clean."""
    try:
        if not os.path.isdir(IG_PUBLISH_DIR):
            return
        now = time.time()
        for fname in os.listdir(IG_PUBLISH_DIR):
            if not IG_FILENAME_RE.match(fname):
                continue
            fpath = os.path.join(IG_PUBLISH_DIR, fname)
            try:
                if (now - os.path.getmtime(fpath)) > max_age_seconds:
                    os.remove(fpath)
            except Exception:
                pass
    except Exception:
        pass


def save_temp_instagram_jpeg(image_data_url):
    """
    Validate a base64 JPEG data URL from the 1080p canvas and persist it to `uploads/ig_publish/`.
    Returns (ok: bool, filename_or_None, error_or_None).
    """
    if not image_data_url or not isinstance(image_data_url, str):
        return False, None, 'No se recibió la imagen generada desde el lienzo.'

    raw_b64 = image_data_url.strip()
    if ',' in raw_b64:
        header, raw_b64 = raw_b64.split(',', 1)
        if 'image/jpeg' not in header.lower() and 'image/jpg' not in header.lower():
            return False, None, 'Meta Instagram API requiere formato JPEG. Recarga la página e intenta nuevamente.'

    try:
        img_bytes = base64.b64decode(raw_b64, validate=True)
    except Exception:
        return False, None, 'La imagen enviada está corrupta o mal codificada.'

    if len(img_bytes) < 1024:
        return False, None, 'La imagen generada está vacía.'
    if len(img_bytes) > IG_MAX_IMAGE_BYTES:
        return False, None, 'La imagen supera el límite de 8 MB permitido por Instagram.'
    if not img_bytes.startswith(b'\xff\xd8\xff'):
        return False, None, 'El archivo recibido no es un JPEG válido.'

    os.makedirs(IG_PUBLISH_DIR, exist_ok=True)
    cleanup_old_ig_images()
    filename = f"{uuid.uuid4().hex}.jpg"
    filepath = os.path.join(IG_PUBLISH_DIR, filename)
    with open(filepath, 'wb') as f:
        f.write(img_bytes)
    return True, filename, None


def publish_instagram_image(db, image_url, caption='', media_format='post'):
    """
    Publish an image to Instagram using the official 2-step Content Publishing API:
      1. POST /{ig_account_id}/media  -> creation_id
      2. Poll /{creation_id}?fields=status_code until FINISHED/READY
      3. POST /{ig_account_id}/media_publish -> published media_id
    Returns dict {ok, media_id, permalink, message, code, error}.
    """
    cfg = get_instagram_config(db=db)
    token = cfg['access_token']
    account_id = cfg['account_id']
    username = cfg['username'] or 'siyash.cl'

    if not token or not account_id or not account_id.isdigit():
        return {
            'ok': False,
            'code': 'not_configured',
            'error': 'Instagram API no está conectada aún. Haz clic en "Conectar @siyash.cl (API Oficial)" e ingresa tu Access Token de Meta.',
        }

    if not image_url or not str(image_url).startswith('https://'):
        return {
            'ok': False,
            'code': 'invalid_image_url',
            'error': 'La URL pública de la imagen debe usar HTTPS (Meta no puede descargar imágenes desde localhost sin túnel HTTPS).',
        }

    base_url, _resolved_mode = _resolve_api_base(token, cfg['api_mode'])
    is_story = (str(media_format or 'post').lower() == 'story')

    # Step 1: Create media container
    create_payload = {
        'image_url': image_url,
        'access_token': token,
    }
    if is_story:
        create_payload['media_type'] = 'STORIES'
    else:
        create_payload['caption'] = (caption or '')[:2200]

    ok1, _st1, d1, err1 = _graph_request(f"{base_url}/{account_id}/media", method='POST', form_data=create_payload, timeout=25)
    if not ok1 or not d1.get('id'):
        return {
            'ok': False,
            'code': 'container_failed',
            'error': f"Meta no pudo procesar la imagen para @{username}: {err1 or 'respuesta sin ID de contenedor'}",
        }
    creation_id = str(d1['id']).strip()
    if not _SAFE_GRAPH_ID_RE.match(creation_id):
        return {
            'ok': False,
            'code': 'container_failed',
            'error': f"Respuesta inválida de Meta al crear el contenedor para @{username}.",
        }

    # Step 2: Poll container status briefly so Meta finishes fetching the JPEG before publish
    status_q = urllib.parse.urlencode({'fields': 'status_code', 'access_token': token})
    for _attempt in range(6):
        ok_s, _sts, ds, _errs = _graph_request(f"{base_url}/{creation_id}?{status_q}", method='GET', timeout=10)
        if ok_s:
            sc = str(ds.get('status_code') or '').upper()
            if sc in ('FINISHED', 'PUBLISHED', 'READY'):
                break
            if sc in ('ERROR', 'EXPIRED'):
                return {
                    'ok': False,
                    'code': 'container_error',
                    'error': f"Instagram reportó un error al procesar la imagen (estado: {sc}). Verifica que https://siyash.cl sea accesible públicamente.",
                }
        time.sleep(1.5)

    # Step 3: Publish container
    pub_payload = {
        'creation_id': creation_id,
        'access_token': token,
    }
    ok2, _st2, d2, err2 = _graph_request(f"{base_url}/{account_id}/media_publish", method='POST', form_data=pub_payload, timeout=25)
    if not ok2 or not d2.get('id'):
        return {
            'ok': False,
            'code': 'publish_failed',
            'error': f"La imagen se subió a Meta pero falló la publicación final en @{username}: {err2 or 'sin ID publicado'}",
        }

    media_id = str(d2['id']).strip()
    permalink = f"https://www.instagram.com/{username}/"
    if _SAFE_GRAPH_ID_RE.match(media_id):
        try:
            pq = urllib.parse.urlencode({'fields': 'permalink', 'access_token': token})
            ok3, _st3, d3, _err3 = _graph_request(f"{base_url}/{media_id}?{pq}", method='GET', timeout=8)
            raw_link = d3.get('permalink') if isinstance(d3, dict) else None
            if ok3 and isinstance(raw_link, str) and raw_link.startswith('https://'):
                permalink = raw_link
        except Exception:
            pass

    kind_txt = 'Story (9:16)' if is_story else 'Post (1:1)'
    return {
        'ok': True,
        'media_id': media_id,
        'permalink': permalink,
        'message': f"¡{kind_txt} publicado oficialmente en @{username}!",
    }
