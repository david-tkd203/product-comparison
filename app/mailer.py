import os
import re
import smtplib
from email.header import Header
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.application import MIMEApplication
from email.utils import formataddr, formatdate, make_msgid, parseaddr
from flask import render_template
from markupsafe import Markup, escape

SMTP_HOST = os.environ.get('SMTP_HOST', '')
SMTP_PORT = int(os.environ.get('SMTP_PORT', 587) or 587)
SMTP_USER = os.environ.get('SMTP_USER', '')
SMTP_PASSWORD = os.environ.get('SMTP_PASSWORD', '')
SMTP_FROM = os.environ.get('SMTP_FROM', 'Siyash Perfumería <contacto@siyash.cl>')
SMTP_SECURE = os.environ.get('SMTP_SECURE', 'tls')  # 'tls', 'ssl', or 'none'

_SMTP_SETTING_KEYS = (
    'smtp_host',
    'smtp_port',
    'smtp_user',
    'smtp_password',
    'smtp_from',
    'smtp_secure',
)


def _load_smtp_settings_from_db(db=None):
    """Load optional SMTP overrides stored in the `settings` table."""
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
        placeholders = ','.join(['%s'] * len(_SMTP_SETTING_KEYS))
        cur.execute(
            f"SELECT setting_key, setting_value FROM settings WHERE setting_key IN ({placeholders})",
            list(_SMTP_SETTING_KEYS),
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


def _strip_crlf(value):
    return re.sub(r'[\r\n]+', ' ', str(value or '')).strip()


def get_smtp_config(db=None):
    """Resolve effective SMTP configuration (DB settings override env vars)."""
    db_cfg = _load_smtp_settings_from_db(db=db)

    env_host = _strip_crlf(os.environ.get('SMTP_HOST', '') or SMTP_HOST or '')
    env_port_raw = _strip_crlf(os.environ.get('SMTP_PORT', '') or str(SMTP_PORT or 587))
    env_user = _strip_crlf(os.environ.get('SMTP_USER', '') or SMTP_USER or '')
    env_pass = os.environ.get('SMTP_PASSWORD', '') or SMTP_PASSWORD or ''
    env_from = _strip_crlf(os.environ.get('SMTP_FROM', '') or SMTP_FROM or 'Siyash Perfumería <contacto@siyash.cl>')
    env_secure = _strip_crlf(os.environ.get('SMTP_SECURE', '') or SMTP_SECURE or 'tls').lower()

    host = _strip_crlf(db_cfg.get('smtp_host') or env_host).split()[0] if _strip_crlf(db_cfg.get('smtp_host') or env_host) else ''
    port_raw = _strip_crlf(db_cfg.get('smtp_port') or env_port_raw)
    try:
        port = int(port_raw)
        if not (1 <= port <= 65535):
            port = 587
    except (TypeError, ValueError):
        port = 587

    user = _strip_crlf(db_cfg.get('smtp_user') or env_user)
    password = db_cfg.get('smtp_password') or env_pass
    from_addr = _strip_crlf(db_cfg.get('smtp_from') or env_from)
    secure = _strip_crlf(db_cfg.get('smtp_secure') or env_secure or 'tls').lower()
    if secure not in ('tls', 'ssl', 'none'):
        secure = 'tls'

    if db_cfg.get('smtp_host') or db_cfg.get('smtp_user') or db_cfg.get('smtp_password'):
        source = 'db'
    elif env_host or env_user or env_pass:
        source = 'env'
    else:
        source = 'none'

    return {
        'host': host,
        'port': port,
        'user': user,
        'password': password,
        'from_addr': from_addr,
        'secure': secure,
        'source': source,
    }


def get_smtp_status(db=None):
    """Return a safe, password-free summary of SMTP configuration status."""
    cfg = get_smtp_config(db=db)
    missing = []
    if not cfg['host']:
        missing.append('servidor (SMTP_HOST)')
    if not cfg['user']:
        missing.append('usuario (SMTP_USER)')
    if not cfg['password']:
        missing.append('contraseña (SMTP_PASSWORD)')
    return {
        'configured': len(missing) == 0,
        'missing': missing,
        'host': cfg['host'],
        'port': cfg['port'],
        'user': cfg['user'],
        'has_password': bool(cfg['password']),
        'from_addr': cfg['from_addr'],
        'secure': cfg['secure'],
        'source': cfg['source'],
    }


def _format_from_and_envelope(from_header, fallback_user=''):
    """Encode display name as RFC 2047 UTF-8 and extract ASCII bare envelope address."""
    safe_from = _strip_crlf(from_header)
    safe_user = _strip_crlf(fallback_user)
    display_name, addr = parseaddr(safe_from)
    addr = _strip_crlf(addr)
    if '@' not in addr and '@' in safe_user:
        addr = safe_user
    if not addr or any(c.isspace() for c in addr):
        addr = 'contacto@siyash.cl'
    display_name = _strip_crlf(display_name)
    if display_name:
        encoded_from = formataddr((str(Header(display_name, 'utf-8')), addr))
    else:
        encoded_from = addr
    return encoded_from, addr


def _html_to_plain_text(html_content):
    """Best-effort plain-text fallback for multipart/alternative emails."""
    if not html_content:
        return ''
    text = re.sub(r'(?is)<(script|style).*?>.*?</\1>', ' ', html_content)
    text = re.sub(r'(?i)<br\s*/?>', '\n', text)
    text = re.sub(r'(?i)</(p|div|tr|li|h[1-6])>', '\n', text)
    text = re.sub(r'(?s)<[^>]+>', ' ', text)
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def _sanitize_cta_url(url):
    u = (url or '').strip()
    if not u:
        return ''
    lower = u.lower()
    if lower.startswith('https://') or lower.startswith('http://'):
        return u
    return ''


def _format_plain_body_to_html(body_text):
    """Escape HTML and preserve line breaks cleanly for email body rendering."""
    raw = (body_text or '').strip()
    if not raw:
        return ''
    escaped = str(escape(raw))
    return Markup(escaped.replace('\r\n', '<br>').replace('\n', '<br>'))


def send_email_detailed(to_email, subject, html_content, attachments=None, text_content=None, db=None):
    """
    Send an email via SMTP and return (ok: bool, message: str, code: str).
    Never silently fakes success when SMTP is not configured or fails.
    """
    recipient = (to_email or '').strip()
    if not recipient or '@' not in recipient or '\r' in recipient or '\n' in recipient:
        return False, f"Correo destinatario inválido: {recipient or '(vacío)'}.", 'invalid_recipient'

    clean_subject = _strip_crlf(subject or 'Siyash Perfumería') or 'Siyash Perfumería'
    cfg = get_smtp_config(db=db)
    missing = []
    if not cfg['host']:
        missing.append('SMTP_HOST')
    if not cfg['user']:
        missing.append('SMTP_USER')
    if not cfg['password']:
        missing.append('SMTP_PASSWORD')
    if missing:
        detail = (
            f"Servidor SMTP no configurado (faltan: {', '.join(missing)}). "
            "Configura tus credenciales SMTP en el panel o en Dokploy para enviar correos reales."
        )
        print(f"[MAILER NOT CONFIGURED] Cannot send '{clean_subject}' to <{recipient}>: missing {', '.join(missing)}")
        return False, detail, 'smtp_not_configured'

    encoded_from, envelope_from = _format_from_and_envelope(cfg['from_addr'], cfg['user'])
    domain = envelope_from.split('@', 1)[1] if '@' in envelope_from else 'siyash.cl'

    plain_fallback = text_content if text_content is not None else _html_to_plain_text(html_content)

    server = None
    try:
        alt_part = MIMEMultipart('alternative')
        if plain_fallback:
            alt_part.attach(MIMEText(plain_fallback, 'plain', 'utf-8'))
        alt_part.attach(MIMEText(html_content, 'html', 'utf-8'))

        if attachments:
            msg = MIMEMultipart('mixed')
            msg.attach(alt_part)
            for att in attachments:
                filename = att[0]
                file_bytes = att[1]
                part = MIMEApplication(file_bytes, Name=filename)
                part['Content-Disposition'] = f'attachment; filename="{filename}"'
                msg.attach(part)
        else:
            msg = alt_part

        msg['Subject'] = Header(clean_subject, 'utf-8')
        msg['From'] = encoded_from
        msg['To'] = recipient
        msg['Date'] = formatdate(localtime=True)
        msg['Message-ID'] = make_msgid(domain=domain)

        if cfg['secure'] == 'ssl' or cfg['port'] == 465:
            server = smtplib.SMTP_SSL(cfg['host'], cfg['port'], timeout=15)
        else:
            server = smtplib.SMTP(cfg['host'], cfg['port'], timeout=15)
            server.ehlo()
            if cfg['secure'] != 'none':
                server.starttls()
                server.ehlo()

        server.login(cfg['user'], cfg['password'])
        refused = server.sendmail(envelope_from, [recipient], msg.as_string())
        if refused:
            detail = f"El servidor SMTP rechazó el destinatario {recipient}: {refused}"
            print(f"[MAILER ERROR] {detail}")
            return False, detail, 'smtp_recipient_refused'

        print(f"[MAILER] Email '{clean_subject}' successfully sent to <{recipient}> via {cfg['host']}:{cfg['port']}.")
        return True, f"Correo enviado correctamente a {recipient} vía {cfg['host']}:{cfg['port']}.", 'sent'

    except smtplib.SMTPAuthenticationError as e:
        smtp_err = e.smtp_error.decode('utf-8', errors='replace') if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
        detail = (
            f"Error de autenticación SMTP ({e.smtp_code}): verifica usuario y contraseña "
            f"(en Gmail/Google Workspace debes usar una Contraseña de Aplicación). Detalle: {smtp_err}"
        )
        print(f"[MAILER AUTH ERROR] {recipient}: {e}")
        return False, detail, 'smtp_auth_error'
    except smtplib.SMTPRecipientsRefused as e:
        detail = f"El servidor rechazó el correo destinatario {recipient}: {e}"
        print(f"[MAILER RECIPIENT ERROR] {recipient}: {e}")
        return False, detail, 'smtp_recipient_refused'
    except smtplib.SMTPSenderRefused as e:
        smtp_err = e.smtp_error.decode('utf-8', errors='replace') if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
        detail = (
            f"El servidor rechazó el remitente '{envelope_from}' ({e.smtp_code}). "
            f"Asegúrate de que el correo remitente coincida con tu cuenta SMTP autorizada. Detalle: {smtp_err}"
        )
        print(f"[MAILER SENDER ERROR] {envelope_from}: {e}")
        return False, detail, 'smtp_sender_refused'
    except (smtplib.SMTPConnectError, TimeoutError, OSError) as e:
        detail = f"No se pudo conectar al servidor SMTP {cfg['host']}:{cfg['port']} ({cfg['secure'].upper()}): {e}"
        print(f"[MAILER CONNECT ERROR] {cfg['host']}:{cfg['port']}: {e}")
        return False, detail, 'smtp_connect_error'
    except Exception as e:
        detail = f"Error SMTP al enviar a {recipient}: {e}"
        print(f"[MAILER ERROR] Failed to send email to <{recipient}>: {e}")
        return False, detail, 'smtp_error'
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                try:
                    server.close()
                except Exception:
                    pass


def send_email(to_email, subject, html_content, attachments=None, text_content=None):
    """Backwards-compatible boolean wrapper around send_email_detailed()."""
    ok, _detail, _code = send_email_detailed(
        to_email,
        subject,
        html_content,
        attachments=attachments,
        text_content=text_content,
    )
    return ok


def send_welcome_email(to_email, nombre):
    try:
        html = render_template('emails/bienvenida.html', nombre=nombre)
        return send_email(to_email, "Bienvenido al Club Siyash | +100 Puntos de Regalo", html)
    except Exception as e:
        print(f"[MAILER ERROR] render welcome email failed: {e}")
        return False


def send_order_placed_email(to_email, order_data):
    """Disparado inmediatamente al registrar la orden en la web."""
    try:
        html = render_template(
            'emails/pedido_realizado.html',
            order_id=order_data.get('id'),
            nombre=order_data.get('nombre'),
            items=order_data.get('items', []),
            subtotal=order_data.get('subtotal'),
            descuento=order_data.get('descuento', 0),
            cupon_codigo=order_data.get('cupon_codigo'),
            total=order_data.get('total', 0)
        )
        return send_email(to_email, f"Pedido #{order_data.get('id')} Registrado con Éxito | Siyash Perfumería", html)
    except Exception as e:
        print(f"[MAILER ERROR] render order placed email failed: {e}")
        return False


def send_order_confirmation_email(to_email, order_data, attach_boleta=True):
    """Disparado cuando el pago está confirmado. Genera y adjunta la Boleta PDF."""
    try:
        attachments = None
        if attach_boleta:
            try:
                from .boleta import generate_boleta_pdf
                pdf_bytes = generate_boleta_pdf(order_data)
                order_num = order_data.get('id', '000')
                attachments = [(f"Boleta_Siyash_{order_num:06d}.pdf", pdf_bytes, "application/pdf")]
            except Exception as e:
                print(f"[MAILER WARNING] No se pudo generar la boleta PDF: {e}")

        html = render_template(
            'emails/pedido_confirmado.html',
            order_id=order_data.get('id'),
            nombre=order_data.get('nombre'),
            items=order_data.get('items', []),
            subtotal=order_data.get('subtotal'),
            descuento=order_data.get('descuento', 0),
            cupon_codigo=order_data.get('cupon_codigo'),
            total=order_data.get('total', 0),
            puntos_ganados=order_data.get('puntos_ganados', 0)
        )
        subject = f"Pago Confirmado y Boleta #{order_data.get('id')} | Siyash Perfumería"
        return send_email(to_email, subject, html, attachments=attachments)
    except Exception as e:
        print(f"[MAILER ERROR] render order confirmation email failed: {e}")
        return False


def send_order_shipped_email(to_email, tracking_data):
    try:
        html = render_template(
            'emails/pedido_enviado.html',
            order_id=tracking_data.get('id'),
            nombre=tracking_data.get('nombre'),
            courier=tracking_data.get('courier', 'Starken'),
            tracking_number=tracking_data.get('tracking_number'),
            tracking_url=tracking_data.get('tracking_url'),
            direccion_envio=tracking_data.get('direccion_envio')
        )
        return send_email(to_email, f"Tu Pedido #{tracking_data.get('id')} va en Camino | Siyash", html)
    except Exception as e:
        print(f"[MAILER ERROR] render order shipped email failed: {e}")
        return False


def send_order_delivered_email(to_email, order_data):
    try:
        html = render_template(
            'emails/pedido_entregado.html',
            order_id=order_data.get('id'),
            nombre=order_data.get('nombre'),
            fecha_entrega=order_data.get('fecha_entrega')
        )
        return send_email(to_email, f"¡Tu Pedido #{order_data.get('id')} ha sido Entregado! | Siyash", html)
    except Exception as e:
        print(f"[MAILER ERROR] render order delivered email failed: {e}")
        return False


def send_order_cancelled_email(to_email, order_data):
    try:
        html = render_template(
            'emails/pedido_cancelado.html',
            order_id=order_data.get('id'),
            nombre=order_data.get('nombre'),
            motivo_cancelacion=order_data.get('motivo_cancelacion')
        )
        return send_email(to_email, f"Actualización: Pedido #{order_data.get('id')} Cancelado | Siyash", html)
    except Exception as e:
        print(f"[MAILER ERROR] render order cancelled email failed: {e}")
        return False


def send_refund_email(to_email, refund_data):
    try:
        html = render_template(
            'emails/devolucion_reembolso.html',
            order_id=refund_data.get('id'),
            nombre=refund_data.get('nombre'),
            monto_reembolsado=refund_data.get('monto_reembolsado'),
            tipo_resolucion=refund_data.get('tipo_resolucion', 'Transferencia Bancaria'),
            numero_comprobante=refund_data.get('numero_comprobante')
        )
        return send_email(to_email, f"Comprobante de Devolución Orden #{refund_data.get('id')} | Siyash", html)
    except Exception as e:
        print(f"[MAILER ERROR] render refund email failed: {e}")
        return False


def send_reward_redemption_email(to_email, nombre, reward_name, code, spent, remaining):
    try:
        html = render_template(
            'emails/canje_premio.html',
            nombre=nombre,
            premio_nombre=reward_name,
            codigo_canje=code,
            puntos_gastados=spent,
            puntos_restantes=remaining
        )
        return send_email(to_email, f"Tu código de regalo {code} | Club Siyash", html)
    except Exception as e:
        print(f"[MAILER ERROR] render reward redemption email failed: {e}")
        return False


def send_promo_coupon_email(to_email, nombre, promo_data):
    try:
        html = render_template(
            'emails/promocion_cupon.html',
            nombre=nombre,
            titulo_promo=promo_data.get('titulo_promo', 'Beneficio Exclusivo'),
            tag_promo=promo_data.get('tag_promo', 'CLUB SIYASH VIP'),
            valor_descuento=promo_data.get('valor_descuento', '15% DE DESCUENTO'),
            codigo_cupon=promo_data.get('codigo_cupon', 'CYBERSIYASH'),
            minimo_compra=promo_data.get('minimo_compra', ''),
            fecha_expiracion=promo_data.get('fecha_expiracion', '')
        )
        return send_email(to_email, f"{promo_data.get('titulo_promo', 'Beneficio Exclusivo')} | Siyash Perfumería", html)
    except Exception as e:
        print(f"[MAILER ERROR] render promo coupon email failed: {e}")
        return False


def send_abandoned_cart_email(to_email, nombre, items, cart_url):
    try:
        html = render_template(
            'emails/carrito_abandonado.html',
            nombre=nombre,
            items=items,
            cart_url=cart_url
        )
        return send_email(to_email, "Tus fragancias favoritas te están esperando | Siyash", html)
    except Exception as e:
        print(f"[MAILER ERROR] render abandoned cart email failed: {e}")
        return False


def send_password_reset_email(to_email, nombre, reset_link, expira_horas=24):
    try:
        html = render_template(
            'emails/recuperar_password.html',
            nombre=nombre,
            reset_link=reset_link,
            expira_horas=expira_horas
        )
        return send_email(to_email, "Restablece tu Contraseña | Club Siyash", html)
    except Exception as e:
        print(f"[MAILER ERROR] render password reset email failed: {e}")
        return False


def send_account_deleted_email(to_email, nombre):
    try:
        html = render_template(
            'emails/cuenta_eliminada.html',
            nombre=nombre,
            email=to_email
        )
        return send_email(to_email, "Confirmación de Eliminación de Cuenta | Siyash Perfumería", html)
    except Exception as e:
        print(f"[MAILER ERROR] render account deleted email failed: {e}")
        return False


def render_announcement_html(announcement_data):
    """Render the announcement email HTML template safely with preserved line breaks."""
    return render_template(
        'emails/comunicado.html',
        titulo_comunicado=(announcement_data.get('titulo') or 'Comunicado Oficial').strip(),
        tag_comunicado=(announcement_data.get('tag') or 'COMUNICADO OFICIAL').strip(),
        subtitulo=(announcement_data.get('subtitulo') or '').strip(),
        nombre=(announcement_data.get('nombre') or 'Cliente Siyash').strip(),
        cuerpo_comunicado=_format_plain_body_to_html(announcement_data.get('cuerpo', '')),
        cta_url=_sanitize_cta_url(announcement_data.get('cta_url')),
        cta_texto=(announcement_data.get('cta_texto') or 'VER MÁS').strip(),
    )


def send_announcement_email_detailed(to_email, announcement_data, db=None):
    """Render and send an announcement email, returning (ok, detail, code)."""
    try:
        titulo = (announcement_data.get('titulo') or 'Comunicado Oficial').strip()
        subtitulo = (announcement_data.get('subtitulo') or '').strip()
        cuerpo = (announcement_data.get('cuerpo') or '').strip()
        cta_texto = (announcement_data.get('cta_texto') or 'VER MÁS').strip()
        cta_url = _sanitize_cta_url(announcement_data.get('cta_url'))
        nombre = (announcement_data.get('nombre') or 'Cliente Siyash').strip()

        html = render_announcement_html(announcement_data)
        text_lines = [
            f"SIYASH PERFUMERÍA — {(announcement_data.get('tag') or 'COMUNICADO OFICIAL').strip()}",
            "",
            titulo,
        ]
        if subtitulo:
            text_lines.append(subtitulo)
        text_lines.extend([
            "",
            f"Estimado/a {nombre},",
            "",
            cuerpo,
        ])
        if cta_url:
            text_lines.extend(["", f"{cta_texto}: {cta_url}"])
        text_lines.extend([
            "",
            "---",
            "Siyash Perfumería · https://siyash.cl · WhatsApp +56 9 6667 7525 · @siyash.cl",
        ])
        subject = f"{titulo} | Siyash"
        return send_email_detailed(to_email, subject, html, text_content="\n".join(text_lines), db=db)
    except Exception as e:
        print(f"[MAILER ERROR] render announcement email failed: {e}")
        return False, f"Error preparando el correo del comunicado: {e}", 'render_error'


def send_announcement_email(to_email, announcement_data, db=None):
    ok, _detail, _code = send_announcement_email_detailed(to_email, announcement_data, db=db)
    return ok
