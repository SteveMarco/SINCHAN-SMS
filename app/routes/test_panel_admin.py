from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app import db
from app.models.user import User, Role
from app.models.activity import ActivityLog
from app.models.sms import SMSNumber, SMDRange
from app.permissions import page_required
from datetime import datetime

test_panel_bp = Blueprint('test_panel', __name__)


@test_panel_bp.route('/admin/create-test-panel', methods=['GET', 'POST'])
@login_required
@page_required('create_test_panel')
def create_test_panel():
    if not current_user.is_admin():
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        username = (request.form.get('username') or '').strip()
        password = request.form.get('password') or ''
        name = request.form.get('name', '').strip()

        if not username or not password:
            flash('Username and password are required.', 'danger')
            return redirect(url_for('test_panel.create_test_panel'))
        if len(password) < 4:
            flash('Password must be at least 4 characters.', 'danger')
            return redirect(url_for('test_panel.create_test_panel'))
        if User.query.filter_by(username=username).first():
            flash('Username already exists.', 'danger')
            return redirect(url_for('test_panel.create_test_panel'))

        client_role = Role.query.filter_by(name='client').first()
        if not client_role:
            flash('Client role not found.', 'danger')
            return redirect(url_for('test_panel.create_test_panel'))

        test_client = User(
            username=username,
            email=f'{username}@test-panel.local',
            role=client_role,
            name=name or username,
            is_active=True,
            is_locked=True   # always locked — this is the whole point of a test panel
        )
        test_client.set_password(password)
        db.session.add(test_client)
        db.session.commit()

        ActivityLog.log(
            current_user.id,
            'create_test_panel',
            f'Created locked test panel: {username}',
            ip_address=request.remote_addr
        )
        flash(f'Test panel "{username}" created and locked.', 'success')
        return redirect(url_for('test_panel.create_test_panel'))

    existing = User.query.filter_by(is_locked=True).order_by(User.created_at.desc()).all()
    ranges = SMDRange.query.filter_by(is_active=True).all()
    panel_numbers = {
        u.id: SMSNumber.query.filter_by(client_id=u.id).order_by(SMSNumber.number).all()
        for u in existing
    }
    number_counts = {u.id: len(nums) for u, nums in zip(existing, panel_numbers.values())}
    return render_template('admin/create_test_panel.html',
        existing=existing, ranges=ranges, number_counts=number_counts,
        panel_numbers=panel_numbers)


@test_panel_bp.route('/admin/test-panel/<int:user_id>/add-numbers', methods=['POST'])
@login_required
@page_required('create_test_panel')
def add_numbers_to_test_panel(user_id):
    if not current_user.is_admin():
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))

    target = User.query.get_or_404(user_id)
    if not target.is_locked:
        flash('This is not a test panel account.', 'danger')
        return redirect(url_for('test_panel.create_test_panel'))

    range_id = request.form.get('range_id', type=int)
    count = request.form.get('count', 0, type=int)

    if not range_id or count <= 0:
        flash('Please choose a range and a valid count.', 'danger')
        return redirect(url_for('test_panel.create_test_panel'))

    sms_range = SMDRange.query.get(range_id)
    if not sms_range:
        flash('Invalid range.', 'danger')
        return redirect(url_for('test_panel.create_test_panel'))

    # Directly assign free numbers to this test panel's client_id — no
    # agent linkage needed. The client-facing pages only ever filter by
    # client_id, so this is all that's required for the test panel to
    # see and receive OTPs on these numbers.
    available = SMSNumber.query.filter_by(
        range_id=range_id,
        client_id=None,
        is_active=True
    ).limit(count).all()

    if not available:
        flash('No available numbers in this range!', 'warning')
        return redirect(url_for('test_panel.create_test_panel'))

    added = 0
    for num in available:
        num.client_id = target.id
        num.status = 'assigned'
        num.assigned_at = datetime.utcnow()
        added += 1
    db.session.commit()

    ActivityLog.log(
        current_user.id,
        'add_numbers_to_test_panel',
        f'Added {added} numbers from {sms_range.prefix} to test panel {target.username}',
        ip_address=request.remote_addr
    )
    flash(f'{added} numbers added to test panel "{target.username}"!', 'success')
    return redirect(url_for('test_panel.create_test_panel'))


@test_panel_bp.route('/admin/test-panel/<int:user_id>/remove-number/<int:number_id>', methods=['POST'])
@login_required
@page_required('create_test_panel')
def remove_number_from_test_panel(user_id, number_id):
    if not current_user.is_admin():
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))

    target = User.query.get_or_404(user_id)
    num = SMSNumber.query.get_or_404(number_id)

    if num.client_id != target.id:
        flash('That number does not belong to this test panel.', 'danger')
        return redirect(url_for('test_panel.create_test_panel'))

    number_str = num.number
    num.client_id = None
    num.status = 'available'
    num.assigned_at = None
    db.session.commit()

    ActivityLog.log(
        current_user.id,
        'remove_number_from_test_panel',
        f'Removed number {number_str} from test panel {target.username}',
        ip_address=request.remote_addr
    )
    flash(f'Number {number_str} removed from "{target.username}".', 'success')
    return redirect(url_for('test_panel.create_test_panel'))


@test_panel_bp.route('/admin/test-panel/<int:user_id>/remove-all-numbers', methods=['POST'])
@login_required
@page_required('create_test_panel')
def remove_all_numbers_from_test_panel(user_id):
    if not current_user.is_admin():
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))

    target = User.query.get_or_404(user_id)
    removed = SMSNumber.query.filter_by(client_id=target.id).update({
        'client_id': None,
        'status': 'available',
        'assigned_at': None
    }, synchronize_session=False)
    db.session.commit()

    ActivityLog.log(
        current_user.id,
        'remove_all_numbers_from_test_panel',
        f'Removed all {removed} numbers from test panel {target.username}',
        ip_address=request.remote_addr
    )
    flash(f'{removed} numbers removed from "{target.username}".', 'success')
    return redirect(url_for('test_panel.create_test_panel'))
