from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app import db
from app.models.user import User, Role
from app.models.activity import ActivityLog
from app.permissions import page_required

agent_admin_bp = Blueprint('agent_admin', __name__)


@agent_admin_bp.route('/admin/create-agent', methods=['GET', 'POST'])
@login_required
@page_required('create_agent')
def create_agent():
    if not current_user.is_admin():
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        name = request.form.get('name')
        company = request.form.get('company')
        country = request.form.get('country')
        contact = request.form.get('contact')
        sms_limit = request.form.get('sms_limit', 0, type=int)

        if not username or not email or not password:
            flash('Username, email, and password are required.', 'danger')
            return redirect(url_for('agent_admin.create_agent'))
        if User.query.filter_by(username=username).first():
            flash('Username already exists.', 'danger')
            return redirect(url_for('agent_admin.create_agent'))
        if User.query.filter_by(email=email).first():
            flash('Email already registered.', 'danger')
            return redirect(url_for('agent_admin.create_agent'))

        agent_role = Role.query.filter_by(name='agent').first()
        if not agent_role:
            flash('Agent role not found.', 'danger')
            return redirect(url_for('agent_admin.create_agent'))

        agent = User(
            username=username,
            email=email,
            role=agent_role,
            name=name,
            company=company,
            country=country,
            contact=contact,
            sms_limit=sms_limit,
            is_active=True
        )
        agent.set_password(password)
        agent.generate_api_token()
        db.session.add(agent)
        db.session.commit()

        ActivityLog.log(
            current_user.id,
            'create_agent',
            f'Created agent {username}',
            ip_address=request.remote_addr
        )
        flash(f'Agent {username} created successfully.', 'success')
        return redirect(url_for('agent_admin.create_agent'))

    return render_template('admin/create_agent.html')
