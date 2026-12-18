import hmac
import logging
import os
from urllib.parse import urlsplit

from flask import Blueprint, request, redirect, url_for, flash, render_template
from flask_login import login_user, logout_user, UserMixin, login_required

auth_bp = Blueprint('auth', __name__)
logger = logging.getLogger(__name__)

class AdminUser(UserMixin):
    def __init__(self, id, username):
        self.id = str(id)  # Flask-Login requiere que el id sea una cadena
        self.username = username

    @property
    def is_admin(self):
        return True


def _safe_next_url(target: str | None) -> str | None:
    if not target or "\\" in target or any(ord(char) < 32 for char in target):
        return None
    try:
        destination = urlsplit(target)
    except ValueError:
        return None
    if destination.scheme or destination.netloc:
        if destination.scheme not in {"http", "https"} or destination.netloc != request.host:
            return None
        return destination._replace(scheme="", netloc="").geturl() or "/"
    if not target.startswith("/") or target.startswith("//"):
        return None
    return target


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        admin_username = os.getenv("ADMIN_USERNAME")
        admin_password = os.getenv("ADMIN_PASSWORD")
        credentials_match = bool(
            admin_username
            and admin_password
            and username
            and password
            and hmac.compare_digest(username.encode("utf-8"), admin_username.encode("utf-8"))
            and hmac.compare_digest(password.encode("utf-8"), admin_password.encode("utf-8"))
        )
        if credentials_match:
            user = AdminUser(1, username)
            login_user(user)
            flash("Bienvenido, administrador.", "success")
            logger.info("Admin login successful")
            next_page = _safe_next_url(request.args.get('next'))
            return redirect(next_page or url_for('admin.index'))
        else:
            flash("Credenciales inválidas.", "error")
            logger.warning("Failed admin login attempt")
    return render_template('login.html')

@auth_bp.route('/logout')
@login_required
def logout():
    logger.info("Cerrando sesión del usuario %s", request.remote_addr)
    logout_user()
    flash("Has cerrado sesión.", "info")
    return redirect(url_for('auth.login'))
