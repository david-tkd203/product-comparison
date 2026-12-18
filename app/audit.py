import json
from flask import request, session, has_request_context

from .db import get_db_direct

VALID_CATEGORIES = ('mitigacion', 'admin', 'cliente', 'sistema')
VALID_SEVERITIES = ('info', 'success', 'warning', 'danger')

_SENSITIVE_KEYS = ('password', 'passwd', 'secret', 'token', 'authorization', 'csrf')


def get_client_ip():
    """Return the client IP address from the active Flask request context, or None outside it."""
    if not has_request_context():
        return None
    ip = (request.remote_addr or '').strip()
    if not ip:
        return '127.0.0.1'
    return ip[:64]


def _sanitize_details(details):
    """Convert details to a safe string (max 2000 chars) without leaking sensitive fields."""
    if details is None:
        return None
    if isinstance(details, dict):
        cleaned = {}
        for k, v in details.items():
            kl = str(k).lower()
            if any(sk in kl for sk in _SENSITIVE_KEYS):
                cleaned[k] = '[REDACTED]'
            else:
                cleaned[k] = v
        text = json.dumps(cleaned, ensure_ascii=False, default=str)
    else:
        text = str(details)
    text = text.strip()
    if not text:
        return None
    return text[:2000]


def log_event(
    category,
    action,
    details='',
    severity='info',
    actor_type=None,
    actor_id=None,
    actor_name=None,
    target=None,
    db=None,
):
    """Persist an audit or mitigation event to `audit_logs`.

    Never raises: failures are swallowed cleanly so logging never disrupts
    user requests or unit tests with mocked/offline databases.
    """
    conn = None
    own_conn = False
    cur = None
    try:
        cat = str(category or 'sistema').strip().lower()
        if cat not in VALID_CATEGORIES:
            cat = 'sistema'

        sev = str(severity or 'info').strip().lower()
        if sev not in VALID_SEVERITIES:
            sev = 'info'

        act = str(action or 'unknown').strip()[:100]

        ip_address = None
        user_agent = None
        method = None
        path = None

        if has_request_context():
            ip_address = get_client_ip()
            ua = (request.headers.get('User-Agent') or '').strip()
            user_agent = ua[:250] if ua else None
            m = (request.method or '').strip().upper()
            method = m[:10] if m else None
            p = (request.path or '').strip()
            path = p[:250] if p else None

            if actor_type is None:
                if session.get('user_id'):
                    actor_type = 'admin'
                    if actor_id is None:
                        actor_id = session.get('user_id')
                    if actor_name is None:
                        actor_name = session.get('username')
                elif session.get('customer_id'):
                    actor_type = 'cliente'
                    if actor_id is None:
                        actor_id = session.get('customer_id')
                    if actor_name is None:
                        actor_name = session.get('customer_email') or session.get('customer_nombre')
                else:
                    actor_type = 'system' if cat == 'sistema' else 'anon'
        else:
            actor_type = actor_type or 'system'

        actor_type_clean = str(actor_type or 'system').strip()[:20]
        try:
            actor_id_clean = int(actor_id) if actor_id is not None else None
        except (TypeError, ValueError):
            actor_id_clean = None

        actor_name_clean = str(actor_name).strip()[:150] if actor_name else None
        target_clean = str(target).strip()[:150] if target else None
        details_clean = _sanitize_details(details)

        if db is not None:
            conn = db
            own_conn = False
        else:
            conn = get_db_direct()
            own_conn = True

        cur = conn.cursor()
        cur.execute(
            '''INSERT INTO audit_logs
                   (category, severity, action, actor_type, actor_id, actor_name,
                    target, ip_address, user_agent, method, path, details)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)''',
            [
                cat,
                sev,
                act,
                actor_type_clean,
                actor_id_clean,
                actor_name_clean,
                target_clean,
                ip_address,
                user_agent,
                method,
                path,
                details_clean,
            ],
        )
        if own_conn and hasattr(conn, 'commit'):
            conn.commit()
        return True
    except Exception:
        return False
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


def is_login_throttled(ip_address, scope='admin', max_attempts=5, window_minutes=15):
    """Check whether an IP address has exceeded allowed failed login attempts in the time window.

    Returns (blocked: bool, attempts: int). Fails open (False, 0) if DB is unavailable.
    """
    if not ip_address:
        return False, 0

    conn = None
    cur = None
    try:
        action = f'mitigation.{scope}_login_failed'
        conn = get_db_direct()
        cur = conn.cursor(dictionary=True)
        cur.execute(
            '''SELECT COUNT(*) AS cnt
               FROM audit_logs
               WHERE ip_address = %s
                 AND action = %s
                 AND created_at >= DATE_SUB(NOW(), INTERVAL %s MINUTE)''',
            [str(ip_address)[:64], action, int(window_minutes)],
        )
        row = cur.fetchone()
        if isinstance(row, dict):
            attempts = int(row.get('cnt') or 0)
        elif isinstance(row, (tuple, list)) and row:
            attempts = int(row[0] or 0)
        else:
            attempts = 0
        return attempts >= int(max_attempts), attempts
    except Exception:
        return False, 0
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
