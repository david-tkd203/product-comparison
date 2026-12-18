import os
from flask import request, render_template, redirect, url_for, flash, session, make_response
from werkzeug.security import check_password_hash, generate_password_hash
import io, csv
from .admin import admin_bp
from ..db import get_db
from ..utils import require_login
from ..audit import log_event, is_login_throttled, get_client_ip

_DUMMY_PWHASH = generate_password_hash('siyash-timing-dummy-value')

@admin_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        ip = get_client_ip()

        blocked, attempts = is_login_throttled(ip, scope='admin', max_attempts=5, window_minutes=15)
        if blocked:
            log_event(
                category='mitigacion',
                action='mitigation.admin_login_locked',
                details=f'Bloqueo temporal tras {attempts} intentos fallidos en 15 minutos',
                severity='danger',
                actor_type='anon',
                actor_name=username or None,
                target=f'user:{username}' if username else None,
            )
            flash('Demasiados intentos fallidos. Espera 15 minutos antes de volver a intentar.', 'error')
            return render_template('login.html'), 429

        db = get_db()
        cur = db.cursor(dictionary=True)
        cur.execute('SELECT * FROM users WHERE username = %s', [username])
        user = cur.fetchone()

        pw_hash = (user.get('password_hash') if user else None) or _DUMMY_PWHASH
        pw_valid = check_password_hash(pw_hash, password)

        if not user or not pw_valid:
            try:
                db.close()
            except Exception:
                pass
            log_event(
                category='mitigacion',
                action='mitigation.admin_login_failed',
                details='Usuario o contraseña incorrectos en acceso administrativo',
                severity='warning',
                actor_type='anon',
                actor_name=username or None,
                target=f'user:{username}',
            )
            flash('Usuario o contraseña incorrectos', 'error')
            return render_template('login.html')

        if user.get('is_active') is not None and int(user['is_active']) == 0:
            try:
                db.close()
            except Exception:
                pass
            log_event(
                category='mitigacion',
                action='mitigation.admin_suspended_login',
                details='Intento de acceso con cuenta administrativa suspendida',
                severity='warning',
                actor_type='admin',
                actor_id=user.get('id'),
                actor_name=user.get('username'),
                target=f"admin:{user.get('username')}",
            )
            flash('Tu cuenta de administrador está suspendida.', 'error')
            return render_template('login.html')

        user_role = user.get('role') or 'admin'
        try:
            cur.execute(
                'UPDATE users SET last_login_at = NOW(), last_login_ip = %s WHERE id = %s',
                [ip, user['id']],
            )
            if hasattr(db, 'commit'):
                db.commit()
        except Exception:
            pass
        try:
            db.close()
        except Exception:
            pass

        session.clear()
        session['user_id'] = user['id']
        session['username'] = user['username']
        session['user_role'] = user_role
        log_event(
            category='admin',
            action='admin.login_success',
            details=f'Inicio de sesión exitoso (rol: {user_role})',
            severity='success',
            actor_type='admin',
            actor_id=user['id'],
            actor_name=user['username'],
            target=f"admin:{user['username']}",
        )
        flash(f'Bienvenido, {user["username"]}', 'success')
        return redirect(url_for('admin.admin_productos'))
    return render_template('login.html')

@admin_bp.route('/logout')
def logout():
    if session.get('user_id'):
        log_event(
            category='admin',
            action='admin.logout',
            details='Cierre de sesión de administrador',
            severity='info',
            actor_type='admin',
            actor_id=session.get('user_id'),
            actor_name=session.get('username'),
            target=f"admin:{session.get('username')}" if session.get('username') else None,
        )
    session.clear()
    flash('Sesión cerrada', 'success')
    return redirect(url_for('admin.login'))
