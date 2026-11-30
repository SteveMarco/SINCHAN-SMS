from flask import Blueprint, render_template, request, redirect, url_for, flash, Response
from flask_login import login_required, current_user
from app import db
from app.models.settings import PanelSettings
from app.models.activity import ActivityLog
from app.permissions import page_required

panel_settings_bp = Blueprint('panel_settings', __name__)

ALLOWED_LOGO_TYPES = {
    'image/png': '.png',
    'image/jpeg': '.jpg',
    'image/jpg': '.jpg',
    'image/webp': '.webp',
    'image/svg+xml': '.svg',
}

MAX_LOGO_BYTES = 2 * 1024 * 1024  # 2 MB


@panel_settings_bp.route('/admin/logo', methods=['GET', 'POST'])
@login_required
@page_required('panel_logo')
def logo_settings():
    if not current_user.is_admin():
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        file = request.files.get('logo_file')
        if not file or file.filename == '':
            flash('Please choose an image file.', 'danger')
            return redirect(url_for('panel_settings.logo_settings'))

        mime = file.mimetype
        if mime not in ALLOWED_LOGO_TYPES:
            flash('Unsupported file type. Please upload PNG, JPG, WEBP, or SVG.', 'danger')
            return redirect(url_for('panel_settings.logo_settings'))

        data = file.read()
        if len(data) > MAX_LOGO_BYTES:
            flash('Logo file is too large (max 2 MB).', 'danger')
            return redirect(url_for('panel_settings.logo_settings'))

        settings = PanelSettings.get()
        settings.logo_filename = file.filename
        settings.logo_mime = mime
        settings.logo_data = data
        db.session.commit()

        ActivityLog.log(current_user.id, 'update_logo',
                        f'Updated panel logo: {file.filename}',
                        ip_address=request.remote_addr)

        flash('Logo updated successfully.', 'success')
        return redirect(url_for('panel_settings.logo_settings'))

    settings = PanelSettings.get()
    return render_template('admin/logo_settings.html', settings=settings)


@panel_settings_bp.route('/logo-image')
def logo_image():
    """Public route — serves the uploaded logo. No login required since it's
    also shown on the login page. Returns 404 if no logo has been uploaded yet."""
    settings = PanelSettings.query.get(1)
    if not settings or not settings.logo_data:
        return '', 404
    return Response(settings.logo_data, mimetype=settings.logo_mime or 'image/png')
