from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash, Response
from flask_login import login_required, current_user
from app import db
from app.models.sms import SMDRange, SMSNumber, SMSCDR
from app.models.user import User, Role
from app.models.activity import ActivityLog, News
from app.models.provider import OTPLog
from datetime import datetime, timedelta, date
from functools import wraps
from app.permissions import page_required, PAGE_PERMISSIONS
import csv
import io
import json
import subprocess

admin_bp = Blueprint('admin', __name__)

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for('auth.login'))
        if not current_user.is_admin():
            flash('Admin access required.', 'danger')
            return redirect(url_for('main.dashboard'))
        return f(*args, **kwargs)
    return decorated

# ============ ADMIN DASHBOARD ============

@admin_bp.route('/')
@admin_required
@page_required('overview')
def index():
    total_users = User.query.count()
    active_users = User.query.filter_by(is_active=True).count()
    total_numbers = SMSNumber.query.count()
    total_ranges = SMDRange.query.count()
    total_cdr = SMSCDR.query.count()
    today = datetime.utcnow().date()
    today_sms = SMSCDR.query.filter(
        db.func.date(SMSCDR.created_at) == today
    ).count()
    recent_news = News.query.filter_by(is_active=True).order_by(
        News.created_at.desc()
    ).limit(5).all()
    return render_template('admin/index.html',
        stats={
            'total_users': total_users,
            'active_users': active_users,
            'total_numbers': total_numbers,
            'total_ranges': total_ranges,
            'total_cdr': total_cdr,
            'today_sms': today_sms
        },
        recent_news=recent_news
    )

# ============ USER MANAGEMENT ============

@admin_bp.route('/users')
@admin_required
@page_required('users')
def users():
    page = request.args.get('page', 1, type=int)
    search = request.args.get('search', '')
    role_filter = request.args.get('role', '')
    query = User.query
    if search:
        query = query.filter(
            db.or_(
                User.username.like(f'%{search}%'),
                User.email.like(f'%{search}%'),
                User.name.like(f'%{search}%')
            )
        )
    if role_filter:
        role_obj = Role.query.filter_by(name=role_filter).first()
        if role_obj:
            query = query.filter_by(role_id=role_obj.id)
    users_list = query.order_by(User.created_at.desc()).paginate(
        page=page, per_page=25, error_out=False
    )
    roles = Role.query.all()
    agents = User.query.filter(User.role.has(name='agent')).all()
    return render_template('admin/users.html',
        users=users_list, roles=roles, agents=agents)

@admin_bp.route('/users/view/<int:user_id>')
@admin_required
@page_required('users')
def view_user(user_id):
    user = User.query.get_or_404(user_id)
    return render_template('admin/user_view.html', user=user)

@admin_bp.route('/users/create', methods=['GET', 'POST'])
@admin_required
@page_required('users')
def create_user():
    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        role_id = request.form.get('role_id', type=int)
        agent_id = request.form.get('agent_id', type=int)
        name = request.form.get('name')
        company = request.form.get('company')
        country = request.form.get('country')
        sms_limit = request.form.get('sms_limit', 0, type=int)
        if not username or not email or not password:
            flash('Username, email, and password are required.', 'danger')
            return redirect(url_for('admin.create_user'))
        if User.query.filter_by(username=username).first():
            flash('Username already exists.', 'danger')
            return redirect(url_for('admin.create_user'))
        if User.query.filter_by(email=email).first():
            flash('Email already registered.', 'danger')
            return redirect(url_for('admin.create_user'))
        role = Role.query.get(role_id)
        if not role:
            flash('Invalid role selected.', 'danger')
            return redirect(url_for('admin.create_user'))

        # Only the super admin may create another Admin account. Every
        # other admin — even one with full/unrestricted page permissions —
        # may only create Agent accounts.
        if not current_user.is_super_admin() and role.name != 'agent':
            flash('You are only permitted to create Agent accounts.', 'danger')
            return redirect(url_for('admin.create_user'))

        page_permissions_value = None
        if role.name == 'admin' and request.form.get('permissions_mode') == 'custom':
            selected_perms = request.form.getlist('permissions')
            page_permissions_value = json.dumps(selected_perms)

        user = User(
            username=username,
            email=email,
            role=role,
            name=name,
            company=company,
            country=country,
            agent_id=agent_id if agent_id else None,
            sms_limit=sms_limit,
            is_active=True,
            page_permissions=page_permissions_value
        )
        user.set_password(password)
        user.generate_api_token()
        db.session.add(user)
        db.session.commit()
        ActivityLog.log(
            current_user.id,
            'admin_create_user',
            f'Created user {username} with role {role.display_name}',
            ip_address=request.remote_addr
        )
        flash(f'User {username} created successfully.', 'success')
        return redirect(url_for('admin.users'))
    roles = Role.query.all()
    agents = User.query.filter(User.role.has(name='agent')).all()
    return render_template('admin/user_form.html', roles=roles, agents=agents, user=None,
        page_permissions_choices=PAGE_PERMISSIONS,
        admin_role_id=(Role.query.filter_by(name='admin').first().id if Role.query.filter_by(name='admin').first() else None))

@admin_bp.route('/users/<int:user_id>/edit', methods=['GET', 'POST'])
@admin_required
@page_required('users')
def edit_user(user_id):
    user = User.query.get_or_404(user_id)

    # The super admin account can only ever be edited by itself — no other
    # admin, regardless of their page permissions, may edit, demote, deactivate,
    # or change the password of the super admin.
    if user.is_superadmin and current_user.id != user.id:
        flash('This account cannot be edited.', 'danger')
        return redirect(url_for('admin.users'))

    if request.method == 'POST':
        user.email = request.form.get('email')
        user.name = request.form.get('name')
        user.company = request.form.get('company')
        user.country = request.form.get('country')
        user.skype = request.form.get('skype')
        user.contact = request.form.get('contact')
        user.sms_limit = request.form.get('sms_limit', 0, type=int)
        user.agent_id = request.form.get('agent_id', type=int) or None
        role_id = request.form.get('role_id', type=int)
        if role_id:
            new_role_obj = Role.query.get(role_id)
            # Only the super admin may promote an account to Admin.
            if (new_role_obj and new_role_obj.name == 'admin'
                    and not user.is_superadmin
                    and not current_user.is_super_admin()):
                flash('Only the super admin can assign the Admin role.', 'danger')
                return redirect(url_for('admin.edit_user', user_id=user.id))
            user.role_id = role_id
        user.is_active = bool(request.form.get('is_active'))

        role_obj = Role.query.get(role_id) if role_id else user.role
        if role_obj and role_obj.name == 'admin' and request.form.get('permissions_mode') == 'custom':
            selected_perms = request.form.getlist('permissions')
            user.page_permissions = json.dumps(selected_perms)
        else:
            user.page_permissions = None

        # Even the super admin editing their own profile can never
        # accidentally strip their own admin role, restrict their own page
        # access, or deactivate themselves — those fields are always forced
        # back to full super admin access no matter what the form submitted.
        if user.is_superadmin:
            admin_role_obj = Role.query.filter_by(name='admin').first()
            if admin_role_obj:
                user.role_id = admin_role_obj.id
            user.page_permissions = None
            user.is_active = True

        new_password = request.form.get('password')
        if new_password and len(new_password) >= 6:
            user.set_password(new_password)
        db.session.commit()
        ActivityLog.log(
            current_user.id,
            'admin_edit_user',
            f'Edited user {user.username}',
            ip_address=request.remote_addr
        )
        flash(f'User {user.username} updated.', 'success')
        return redirect(url_for('admin.users'))
    roles = Role.query.all()
    agents = User.query.filter(User.role.has(name='agent')).all()
    return render_template('admin/user_form.html', roles=roles, agents=agents, user=user,
        page_permissions_choices=PAGE_PERMISSIONS,
        admin_role_id=(Role.query.filter_by(name='admin').first().id if Role.query.filter_by(name='admin').first() else None))

@admin_bp.route('/users/<int:user_id>/delete', methods=['POST'])
@admin_required
@page_required('users')
def delete_user(user_id):
    user = User.query.get_or_404(user_id)
    if user.is_superadmin:
        flash('This account cannot be deleted.', 'danger')
        return redirect(url_for('admin.users'))
    if user.id == current_user.id:
        flash('Cannot delete your own account.', 'danger')
        return redirect(url_for('admin.users'))
    username = user.username
    db.session.delete(user)
    db.session.commit()
    ActivityLog.log(current_user.id, 'admin_delete_user', f'Deleted user {username}', ip_address=request.remote_addr)
    flash(f'User {username} deleted.', 'success')
    return redirect(url_for('admin.users'))

@admin_bp.route('/users/<int:user_id>/toggle-status', methods=['POST'])
@admin_required
@page_required('users')
def toggle_user_status(user_id):
    user = User.query.get_or_404(user_id)
    if user.is_superadmin:
        return jsonify({'error': 'This account cannot be modified'}), 400
    if user.id == current_user.id:
        return jsonify({'error': 'Cannot toggle own status'}), 400
    user.is_active = not user.is_active
    db.session.commit()
    return jsonify({'success': True, 'is_active': user.is_active})

# ============ SMS RANGES ============

@admin_bp.route('/ranges')
@admin_required
@page_required('ranges')
def sms_ranges():
    page = request.args.get('page', 1, type=int)
    search = request.args.get('search', '')
    query = SMDRange.query
    if search:
        query = query.filter(
            db.or_(
                SMDRange.prefix.like(f'%{search}%'),
                SMDRange.country.like(f'%{search}%')
            )
        )
    ranges_list = query.order_by(SMDRange.country).paginate(
        page=page, per_page=25, error_out=False
    )
    return render_template('admin/sms_ranges.html', ranges=ranges_list)

@admin_bp.route('/ranges/create', methods=['GET', 'POST'])
@admin_required
@page_required('ranges')
def create_sms_range():
    if request.method == 'POST':
        name = request.form.get('name')
        prefix = request.form.get('prefix')
        country = request.form.get('country')
        test_number = request.form.get('test_number')
        application = request.form.get('application', '')
        daily_limit = request.form.get('daily_limit', 50, type=int)
        payout = request.form.get('payout', 0.0, type=float)
        csv_file = request.files.get('csv_file')
        csv_numbers = []
        if csv_file and csv_file.filename:
            try:
                raw = csv_file.read()
                try:
                    content = raw.decode('utf-8')
                except UnicodeDecodeError:
                    content = raw.decode('latin-1')
                lines = content.strip().split('\n')
                for line in lines:
                    cell = line.split(',')[0].strip()
                    if cell:
                        csv_numbers.append(cell)
            except Exception as e:
                flash(f'Error reading file: {str(e)}', 'danger')
                return redirect(url_for('admin.create_sms_range'))
        sms_range = SMDRange(
            name=name,
            prefix=prefix,
            country=country,
            test_number=test_number,
            application=application if application else None,
            daily_limit=daily_limit,
            payout=payout,
            cost_per_sms=0.005,
            is_active=True
        )
        db.session.add(sms_range)
        db.session.commit()
        created_count = 0
        skip_count = 0
        if csv_numbers:
            existing_numbers = set(
                num[0] for num in db.session.query(SMSNumber.number).all()
            )
            for num_str in csv_numbers:
                num_clean = num_str.strip()
                if not num_clean:
                    continue
                if not num_clean.startswith(prefix):
                    num_clean = f"{prefix}{num_clean}"
                if num_clean in existing_numbers:
                    skip_count += 1
                    continue
                num = SMSNumber(
                    range_id=sms_range.id,
                    number=num_clean,
                    prefix=prefix,
                    status='available',
                    agent_payout=payout,
                    is_active=True
                )
                db.session.add(num)
                created_count += 1
                existing_numbers.add(num_clean)
            db.session.commit()
        ActivityLog.log(
            current_user.id,
            'admin_create_range',
            f'Created range {prefix} and added {created_count} numbers',
            ip_address=request.remote_addr
        )
        result_msg = f'Range {prefix} created with {created_count} numbers.'
        if skip_count > 0:
            result_msg += f' ({skip_count} skipped - already exist)'
        flash(result_msg, 'success')
        return redirect(url_for('admin.sms_ranges'))
    return render_template('admin/range_form.html', range_obj=None)

@admin_bp.route('/ranges/<int:range_id>/edit', methods=['GET', 'POST'])
@admin_required
@page_required('ranges')
def edit_sms_range(range_id):
    range_obj = SMDRange.query.get_or_404(range_id)
    if request.method == 'POST':
        range_obj.name = request.form.get('name')
        range_obj.prefix = request.form.get('prefix')
        range_obj.country = request.form.get('country')
        range_obj.application = request.form.get('application') or None
        range_obj.operator = request.form.get('operator')
        range_obj.network_type = request.form.get('network_type')
        range_obj.mcc = request.form.get('mcc')
        range_obj.mnc = request.form.get('mnc')
        range_obj.daily_limit = request.form.get('daily_limit', 50, type=int)
        new_payout = request.form.get('payout', 0.0, type=float)
        payout_changed = new_payout != range_obj.payout
        range_obj.payout = new_payout
        range_obj.cost_per_sms = request.form.get('cost_per_sms', 0.005, type=float)
        range_obj.currency = request.form.get('currency', 'USD')
        range_obj.rate = request.form.get('rate', 0.0, type=float)
        range_obj.test_number = request.form.get('test_number')
        range_obj.memo = request.form.get('memo')
        range_obj.is_active = bool(request.form.get('is_active'))
        if payout_changed:
            SMSNumber.query.filter_by(range_id=range_obj.id).update(
                {SMSNumber.agent_payout: new_payout}, synchronize_session=False
            )
        db.session.commit()
        ActivityLog.log(
            current_user.id,
            'admin_edit_range',
            f'Edited range {range_obj.prefix}',
            ip_address=request.remote_addr
        )
        flash(f'Range {range_obj.prefix} updated.', 'success')
        return redirect(url_for('admin.sms_ranges'))
    return render_template('admin/range_form.html', range_obj=range_obj)

@admin_bp.route('/ranges/<int:range_id>/delete', methods=['GET', 'POST'])
@admin_required
@page_required('ranges')
def delete_sms_range(range_id):
    range_obj = SMDRange.query.get_or_404(range_id)
    SMSNumber.query.filter_by(range_id=range_id).delete()
    range_info = f'{range_obj.name or range_obj.prefix} - {range_obj.country}'
    db.session.delete(range_obj)
    db.session.commit()
    ActivityLog.log(
        current_user.id,
        'admin_delete_range',
        f'Deleted range {range_info}',
        ip_address=request.remote_addr
    )
    flash(f'Range {range_info} deleted.', 'success')
    return redirect(url_for('admin.sms_ranges'))

# ============ SMS NUMBERS ============

@admin_bp.route('/sms/numbers')
@admin_required
@page_required('numbers')
def sms_numbers():
    per_page = request.args.get('per_page', 50, type=int)
    page = request.args.get('page', 1, type=int)
    search = request.args.get('search', '')
    agent_filter = request.args.get('agent', '')
    query = SMSNumber.query
    if search:
        query = query.filter(SMSNumber.number.like(f'%{search}%'))
    if agent_filter == 'none':
        query = query.filter(SMSNumber.agent_id.is_(None))
    elif agent_filter:
        try:
            agent_id_val = int(agent_filter)
            query = query.filter_by(agent_id=agent_id_val)
        except (TypeError, ValueError):
            pass
    if per_page == 99999:
        all_numbers = query.order_by(SMSNumber.created_at.desc()).all()
        class FakePaginate:
            def __init__(self, items):
                self.items = items
                self.total = len(items)
                self.page = 1
                self.pages = 1
                self.has_prev = False
                self.has_next = False
                self.prev_num = None
                self.next_num = None
        numbers = FakePaginate(all_numbers)
    else:
        numbers = query.order_by(SMSNumber.created_at.desc()).paginate(
            page=page, per_page=per_page, error_out=False
        )
    agent_ids_with_numbers = db.session.query(SMSNumber.agent_id).filter(
        SMSNumber.agent_id.isnot(None)
    ).distinct()
    agents = User.query.filter(User.id.in_(agent_ids_with_numbers)).all()
    return render_template('admin/sms_numbers.html',
        numbers=numbers, agents=agents, per_page=per_page)

@admin_bp.route('/sms/numbers/bulk-delete', methods=['POST'])
@admin_required
@page_required('numbers')
def bulk_delete_numbers():
    number_ids = request.form.getlist('number_ids')
    if not number_ids:
        flash('No numbers selected!', 'danger')
        return redirect(url_for('admin.sms_numbers'))

    try:
        ids = [int(nid) for nid in number_ids]
    except ValueError:
        flash('Invalid selection.', 'danger')
        return redirect(url_for('admin.sms_numbers'))

    try:
        # Detach OTP/CDR history first — otherwise deleting a number that
        # already has SMS history hits a foreign-key constraint. The log
        # rows themselves are kept (for records/audit), just unlinked.
        # Done as bulk UPDATE/DELETE queries (not a per-row Python loop)
        # so this stays fast even for hundreds/thousands of numbers —
        # a per-row loop here was slow enough to time out the worker and
        # cause a 502 Bad Gateway on large selections.
        OTPLog.query.filter(OTPLog.number_id.in_(ids)).update(
            {'number_id': None}, synchronize_session=False)
        SMSCDR.query.filter(SMSCDR.number_id.in_(ids)).update(
            {'number_id': None}, synchronize_session=False)
        deleted = SMSNumber.query.filter(SMSNumber.id.in_(ids)).delete(
            synchronize_session=False)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        flash(f'Could not delete numbers: {e}', 'danger')
        return redirect(url_for('admin.sms_numbers'))
    ActivityLog.log(
        current_user.id,
        'admin_bulk_delete_numbers',
        f'Bulk deleted {deleted} numbers',
        ip_address=request.remote_addr
    )
    flash(f'{deleted} numbers permanently deleted!', 'success')
    return redirect(url_for('admin.sms_numbers'))

@admin_bp.route('/sms/numbers/reclaim', methods=['POST'])
@admin_required
@page_required('numbers')
def admin_reclaim_numbers():
    number_ids = request.form.getlist('number_ids')
    if not number_ids:
        flash('No numbers selected!', 'danger')
        return redirect(url_for('admin.sms_numbers'))
    try:
        ids = [int(nid) for nid in number_ids]
    except ValueError:
        flash('Invalid selection.', 'danger')
        return redirect(url_for('admin.sms_numbers'))
    done = SMSNumber.query.filter(
        SMSNumber.id.in_(ids),
        SMSNumber.agent_id.isnot(None)
    ).update({
        'agent_id': None,
        'client_id': None,
        'client_payout': 0.0,
        'agent_payout': 0.0,
        'status': 'available',
        'assigned_at': None
    }, synchronize_session=False)
    db.session.commit()
    ActivityLog.log(
        current_user.id,
        'admin_reclaim_numbers',
        f'Reclaimed {done} numbers back to range',
        ip_address=request.remote_addr
    )
    flash(f'{done} numbers reclaimed and returned to range!', 'success')
    return redirect(url_for('admin.sms_numbers'))

@admin_bp.route('/sms/numbers/<int:number_id>/reclaim', methods=['POST'])
@admin_required
@page_required('numbers')
def admin_reclaim_single(number_id):
    num = SMSNumber.query.get_or_404(number_id)
    num.agent_id = None
    num.client_id = None
    num.client_payout = 0.0
    num.agent_payout = 0.0
    num.status = 'available'
    num.assigned_at = None
    db.session.commit()
    ActivityLog.log(
        current_user.id,
        'admin_reclaim_single',
        f'Reclaimed number {num.number} back to range',
        ip_address=request.remote_addr
    )
    flash(f'Number {num.number} reclaimed and returned to range!', 'success')
    return redirect(url_for('admin.sms_numbers'))

@admin_bp.route('/sms/numbers/<int:number_id>/delete', methods=['POST'])
@admin_required
@page_required('numbers')
def delete_number(number_id):
    number = SMSNumber.query.get_or_404(number_id)
    num_str = number.number
    # Detach OTP/CDR history first — see bulk_delete_numbers for why.
    OTPLog.query.filter_by(number_id=number.id).update({'number_id': None})
    SMSCDR.query.filter_by(number_id=number.id).update({'number_id': None})
    db.session.delete(number)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        flash(f'Could not delete number: {e}', 'danger')
        return redirect(url_for('admin.sms_numbers'))
    ActivityLog.log(
        current_user.id,
        'admin_delete_number',
        f'Permanently deleted number {num_str}',
        ip_address=request.remote_addr
    )
    flash(f'Number {num_str} permanently deleted.', 'success')
    return redirect(url_for('admin.sms_numbers'))

# ============ SMS CDR ============

@admin_bp.route('/sms/cdr')
@admin_required
@page_required('cdr')
def sms_cdr():
    page = request.args.get('page', 1, type=int)
    fdate1 = request.args.get('fdate1', datetime.utcnow().strftime('%Y-%m-%d'))
    fdate2 = request.args.get('fdate2', datetime.utcnow().strftime('%Y-%m-%d'))
    def parse_date(date_str):
        try:
            return datetime.strptime(date_str, '%Y-%m-%d %H:%M:%S')
        except (ValueError, TypeError):
            try:
                return datetime.strptime(date_str, '%Y-%m-%d')
            except (ValueError, TypeError):
                return datetime.utcnow()
    date1 = parse_date(fdate1)
    date2 = parse_date(fdate2).replace(hour=23, minute=59, second=59)
    query = SMSCDR.query.filter(
        SMSCDR.created_at >= date1,
        SMSCDR.created_at <= date2
    )
    cdr_records = query.order_by(SMSCDR.created_at.desc()).paginate(
        page=page, per_page=50, error_out=False
    )
    totals = db.session.query(
        db.func.count(SMSCDR.id).label('total'),
        db.func.sum(SMSCDR.profit).label('total_profit')
    ).filter(
        SMSCDR.created_at >= date1,
        SMSCDR.created_at <= date2
    ).first()
    return render_template('admin/sms_cdr.html',
        cdr_records=cdr_records,
        totals=totals,
        fdate1=fdate1,
        fdate2=fdate2
    )

# ============ ACTIVITY LOGS ============

@admin_bp.route('/activity')
@admin_required
@page_required('logs')
def activity_logs():
    page = request.args.get('page', 1, type=int)
    user_filter = request.args.get('user', '')
    action_filter = request.args.get('action', '')
    query = ActivityLog.query
    if user_filter:
        query = query.filter_by(user_id=user_filter)
    if action_filter:
        query = query.filter_by(action=action_filter)
    activities = query.order_by(ActivityLog.created_at.desc()).paginate(
        page=page, per_page=50, error_out=False
    )
    users = User.query.all()
    return render_template('admin/activity.html', activities=activities, users=users)

# ============ SYSTEM LOGS (live terminal / systemd output) ============

SYSTEMD_SERVICE_NAME = 'powersms'

@admin_bp.route('/system-logs')
@admin_required
@page_required('system_logs')
def system_logs():
    lines = request.args.get('lines', 20, type=int)
    lines = max(5, min(lines, 500))

    log_text = ""
    error = None

    cmds_to_try = [
        ['journalctl', '-u', SYSTEMD_SERVICE_NAME, '-n', str(lines), '--no-pager'],
        ['sudo', '-n', 'journalctl', '-u', SYSTEMD_SERVICE_NAME, '-n', str(lines), '--no-pager'],
    ]
    last_err = ""
    for cmd in cmds_to_try:
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if result.returncode == 0 and result.stdout.strip():
                log_text = result.stdout.strip()
                error = None
                break
            last_err = (result.stderr or result.stdout or "").strip()
        except FileNotFoundError:
            last_err = "journalctl কমান্ড এই সার্ভারে পাওয়া যায়নি।"
        except Exception as e:
            last_err = str(e)

    if not log_text:
        error = last_err or "কোনো লগ পাওয়া যায়নি।"

    return render_template('admin/system_logs.html',
        log_text=log_text, error=error, lines=lines,
        service_name=SYSTEMD_SERVICE_NAME)



@admin_bp.route('/news')
@admin_required
@page_required('news')
def news():
    page = request.args.get('page', 1, type=int)
    news_list = News.query.order_by(News.created_at.desc()).paginate(
        page=page, per_page=20, error_out=False
    )
    return render_template('admin/news.html', news_list=news_list)

@admin_bp.route('/news/create', methods=['GET', 'POST'])
@admin_required
@page_required('news')
def create_news():
    if request.method == 'POST':
        headline = request.form.get('headline')
        content = request.form.get('content')
        if not headline:
            flash('Headline is required.', 'danger')
            return redirect(url_for('admin.create_news'))
        news_item = News(
            headline=headline,
            content=content,
            created_by=current_user.id,
            is_active=True
        )
        db.session.add(news_item)
        db.session.commit()
        flash('News created.', 'success')
        return redirect(url_for('admin.news'))
    return render_template('admin/news_form.html', news=None)

@admin_bp.route('/news/<int:news_id>/edit', methods=['GET', 'POST'])
@admin_required
@page_required('news')
def edit_news(news_id):
    news_item = News.query.get_or_404(news_id)
    if request.method == 'POST':
        news_item.headline = request.form.get('headline')
        news_item.content = request.form.get('content')
        news_item.is_active = bool(request.form.get('is_active'))
        db.session.commit()
        flash('News updated.', 'success')
        return redirect(url_for('admin.news'))
    return render_template('admin/news_form.html', news=news_item)

@admin_bp.route('/news/<int:news_id>/delete', methods=['POST'])
@admin_required
@page_required('news')
def delete_news(news_id):
    news_item = News.query.get_or_404(news_id)
    db.session.delete(news_item)
    db.session.commit()
    flash('News deleted.', 'success')
    return redirect(url_for('admin.news'))

# ============ RANGE DAILY LIMIT ============

@admin_bp.route('/agent-limits')
@admin_required
@page_required('agent_limits')
def agent_limits():
    ranges = SMDRange.query.filter_by(is_active=True).order_by(SMDRange.country).all()
    return render_template('admin/agent_limits.html', ranges=ranges)

@admin_bp.route('/agent-limits/set/<int:range_id>', methods=['POST'])
@admin_required
@page_required('agent_limits')
def set_range_limit(range_id):
    sms_range = SMDRange.query.get_or_404(range_id)
    daily_limit = request.form.get('daily_limit', 50, type=int)
    sms_range.daily_limit = daily_limit
    db.session.commit()
    flash(f'{sms_range.country} daily limit set to {daily_limit}!', 'success')
    return redirect(url_for('admin.agent_limits'))

@admin_bp.route('/ranges/set-payout/<int:range_id>', methods=['POST'])
@admin_required
@page_required('ranges')
def set_range_payout(range_id):
    sms_range = SMDRange.query.get_or_404(range_id)
    payout = request.form.get('payout', 0.0, type=float)
    sms_range.payout = payout
    # Also apply the new payout to every number already created under this
    # range, so existing numbers immediately start earning at the new rate
    # (matches numbers that still hold this range's payout at the time of
    # their creation — it won't override a rate an admin manually changed
    # for a specific number, but that's not a feature here so all get it).
    updated_count = SMSNumber.query.filter_by(range_id=range_id).update(
        {SMSNumber.agent_payout: payout}, synchronize_session=False
    )
    db.session.commit()
    flash(f'{sms_range.country} payout set to ${payout:.4f}/OTP for the range and {updated_count} existing number(s)!', 'success')
    return redirect(url_for('admin.sms_ranges'))

# ============ AGENT OTP STATS ============

@admin_bp.route('/agent-otp-stats')
@admin_required
@page_required('agent_otp_stats')
def agent_otp_stats():
    today = datetime.utcnow().date()
    week_ago = today - timedelta(days=7)
    first_of_month = today.replace(day=1)

    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 25, type=int)
    search = request.args.get('search', '').strip()

    agents_query = User.query.filter(User.role.has(name='agent'))
    if search:
        agents_query = agents_query.filter(User.username.ilike(f"%{search}%"))
    agents = agents_query.order_by(User.username).all()

    stats = []
    for agent in agents:
        # Count directly from SMSCDR.user_id — this is a permanent snapshot of
        # which agent owned the number at the time each OTP arrived, so it
        # stays accurate even if a number is later reassigned or reclaimed
        # (matches how the Agent Balance page calculates earnings).
        today_count = SMSCDR.query.filter(
            SMSCDR.user_id == agent.id,
            db.func.date(SMSCDR.created_at) == today
        ).count()

        week_count = SMSCDR.query.filter(
            SMSCDR.user_id == agent.id,
            SMSCDR.created_at >= week_ago
        ).count()

        month_count = SMSCDR.query.filter(
            SMSCDR.user_id == agent.id,
            SMSCDR.created_at >= first_of_month
        ).count()

        total_count = SMSCDR.query.filter(
            SMSCDR.user_id == agent.id
        ).count()

        stats.append({
            'agent': agent,
            'today': today_count,
            'week': week_count,
            'month': month_count,
            'total': total_count
        })

    stats.sort(key=lambda x: x['total'], reverse=True)

    total_agents = len(stats)
    start = (page - 1) * per_page
    end = start + per_page
    stats_page = stats[start:end]
    total_pages = max(1, (total_agents + per_page - 1) // per_page)

    return render_template('admin/agent_otp_stats.html',
        stats=stats_page,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        total_agents=total_agents,
        search=search
    )

# ============ CLIENT OTP STATS (AGENT SIDE) ============

@admin_bp.route('/agent/client-otp-stats')
@login_required
def client_otp_stats():
    if not (current_user.is_agent() or current_user.is_admin()):
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))

    from app.models.provider import OTPLog

    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 25, type=int)
    if per_page not in (25, 50):
        per_page = 25
    client_id = request.args.get('client_id', type=int)

    today = datetime.utcnow().date()
    week_ago = today - timedelta(days=7)
    first_of_month = today.replace(day=1)

    query = User.query.filter_by(agent_id=current_user.id)
    if client_id:
        query = query.filter_by(id=client_id)

    clients_page = query.order_by(User.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    stats = []
    for client in clients_page.items:
        number_ids = [n.id for n in SMSNumber.query.filter_by(client_id=client.id).all()]

        if not number_ids:
            stats.append({
                'client': client,
                'today': 0,
                'week': 0,
                'month': 0,
                'total': 0
            })
            continue

        today_count = OTPLog.query.filter(
            OTPLog.number_id.in_(number_ids),
            db.func.date(OTPLog.received_at) == today
        ).count()

        week_count = OTPLog.query.filter(
            OTPLog.number_id.in_(number_ids),
            OTPLog.received_at >= week_ago
        ).count()

        month_count = OTPLog.query.filter(
            OTPLog.number_id.in_(number_ids),
            OTPLog.received_at >= first_of_month
        ).count()

        total_count = OTPLog.query.filter(
            OTPLog.number_id.in_(number_ids)
        ).count()

        stats.append({
            'client': client,
            'today': today_count,
            'week': week_count,
            'month': month_count,
            'total': total_count
        })

    all_clients = User.query.filter_by(agent_id=current_user.id).order_by(User.username.asc()).all()

    return render_template('admin/client_otp_stats.html',
        stats=stats,
        clients_page=clients_page,
        all_clients=all_clients,
        selected_client_id=client_id,
        per_page=per_page
    )

# ============ ADD NUMBERS TO AGENT ============

@admin_bp.route('/add-numbers-to-agent', methods=['GET', 'POST'])
@admin_required
@page_required('add_to_agent')
def add_numbers_to_agent():
    search = request.args.get('search', '')
    agents_query = User.query.filter(User.role.has(name='agent'))
    if search:
        agents_query = agents_query.filter(
            db.or_(
                User.username.like(f'%{search}%'),
                User.name.like(f'%{search}%')
            )
        )
    agents = agents_query.all()
    ranges = SMDRange.query.filter_by(is_active=True).all()
    if request.method == 'POST':
        agent_id = request.form.get('agent_id', type=int)
        range_id = request.form.get('range_id', type=int)
        count = request.form.get('count', 0, type=int)
        if not agent_id or not range_id or count <= 0:
            flash('All fields are required!', 'danger')
            return redirect(url_for('admin.add_numbers_to_agent'))
        agent = User.query.get(agent_id)
        sms_range = SMDRange.query.get(range_id)
        if not agent or not sms_range:
            flash('Invalid agent or range!', 'danger')
            return redirect(url_for('admin.add_numbers_to_agent'))
        available = SMSNumber.query.filter_by(
            range_id=range_id,
            agent_id=None,
            is_active=True
        ).limit(count).all()
        if not available:
            flash('No available numbers in this range!', 'warning')
            return redirect(url_for('admin.add_numbers_to_agent'))
        added = 0
        for num in available:
            num.agent_id = agent_id
            num.status = 'reserved'
            num.assigned_at = datetime.utcnow()
            # Always sync to the range's current payout at assignment time —
            # numbers can otherwise sit at agent_payout=0.0 (their creation-
            # time default) even after the admin sets a payout on the range,
            # since setting the range payout only updates numbers that
            # already existed at that moment, not ones assigned later.
            num.agent_payout = sms_range.payout
            added += 1
        db.session.commit()
        ActivityLog.log(
            current_user.id,
            'admin_add_numbers_to_agent',
            f'Added {added} numbers from {sms_range.prefix} to agent {agent.username}',
            ip_address=request.remote_addr
        )
        flash(f'{added} numbers added to {agent.username} successfully!', 'success')
        return redirect(url_for('admin.add_numbers_to_agent'))
    return render_template('admin/add_numbers_to_agent.html',
        agents=agents, ranges=ranges, search=search)

# ============ AGENT ROUTES ============

@admin_bp.route('/agent/add-numbers', methods=['GET', 'POST'])
@login_required
def agent_add_numbers():
    if not (current_user.is_agent() or current_user.is_admin()):
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))
    if request.method == 'POST':
        range_id = request.form.get('range_id', type=int)
        numbers_count = request.form.get('numbers_count', 0, type=int)
        if not range_id:
            flash('Please select a range.', 'danger')
            return redirect(url_for('admin.agent_add_numbers'))
        sms_range = SMDRange.query.get(range_id)
        if not sms_range:
            flash('Invalid range.', 'danger')
            return redirect(url_for('admin.agent_add_numbers'))
        today_taken = SMSNumber.query.filter(
            SMSNumber.agent_id == current_user.id,
            SMSNumber.range_id == range_id,
            db.func.date(SMSNumber.assigned_at) == date.today()
        ).count()
        daily_remaining = sms_range.daily_limit - today_taken
        if daily_remaining <= 0:
            flash(f'Daily limit reached! Limit: {sms_range.daily_limit}/day', 'danger')
            return redirect(url_for('admin.agent_add_numbers'))
        numbers_count = min(numbers_count, daily_remaining)
        available_numbers = SMSNumber.query.filter_by(
            range_id=range_id,
            agent_id=None,
            is_active=True
        ).limit(numbers_count).all()
        if not available_numbers:
            flash('No available numbers in this range.', 'warning')
            return redirect(url_for('admin.agent_add_numbers'))
        numbers_added = 0
        for num in available_numbers:
            num.agent_id = current_user.id
            num.status = 'reserved'
            num.assigned_at = datetime.utcnow()
            numbers_added += 1
        db.session.commit()
        ActivityLog.log(
            current_user.id,
            'agent_add_numbers',
            f'Added {numbers_added} numbers from range {sms_range.prefix}',
            ip_address=request.remote_addr
        )
        flash(f'{numbers_added} numbers added successfully!', 'success')
        return redirect(url_for('admin.agent_my_numbers'))

    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 25, type=int)
    search = request.args.get('search', '')
    ranges_query = SMDRange.query.filter_by(is_active=True)
    if search:
        ranges_query = ranges_query.filter(
            db.or_(
                SMDRange.name.like(f'%{search}%'),
                SMDRange.country.like(f'%{search}%'),
                SMDRange.prefix.like(f'%{search}%')
            )
        )
    ranges_query = ranges_query.order_by(SMDRange.country)

    if per_page == 99999:
        all_ranges = ranges_query.all()
        class FakePaginate:
            def __init__(self, items):
                self.items = items
                self.total = len(items)
                self.page = 1
                self.pages = 1
                self.has_prev = False
                self.has_next = False
                self.prev_num = None
                self.next_num = None
        ranges = FakePaginate(all_ranges)
    else:
        ranges = ranges_query.paginate(page=page, per_page=per_page, error_out=False)

    current_numbers = SMSNumber.query.filter_by(agent_id=current_user.id).count()
    return render_template('admin/agent_add_numbers.html',
        ranges=ranges,
        current_numbers=current_numbers,
        per_page=per_page
    )

@admin_bp.route('/agent/my-numbers')
@login_required
def agent_my_numbers():
    if not (current_user.is_agent() or current_user.is_admin()):
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 500, type=int)
    search = request.args.get('search', '')
    frange = request.args.get('frange', '')
    fclient = request.args.get('fclient', '')
    query = SMSNumber.query.filter_by(agent_id=current_user.id)
    if search:
        query = query.filter(SMSNumber.number.like(f'%{search}%'))
    if frange:
        try:
            query = query.filter_by(range_id=int(frange))
        except (TypeError, ValueError):
            pass
    if fclient == 'none':
        query = query.filter(SMSNumber.client_id.is_(None))
    elif fclient:
        try:
            query = query.filter_by(client_id=int(fclient))
        except (TypeError, ValueError):
            pass
    if per_page == 99999:
        all_numbers = query.order_by(SMSNumber.number).all()
        class FakePaginate:
            def __init__(self, items):
                self.items = items
                self.total = len(items)
                self.page = 1
                self.pages = 1
                self.has_prev = False
                self.has_next = False
                self.prev_num = None
                self.next_num = None
        numbers = FakePaginate(all_numbers)
    else:
        numbers = query.order_by(SMSNumber.number).paginate(
            page=page, per_page=per_page, error_out=False
        )
    total_numbers = SMSNumber.query.filter_by(agent_id=current_user.id).count()
    assigned_count = SMSNumber.query.filter(
        SMSNumber.agent_id == current_user.id,
        SMSNumber.client_id.isnot(None)
    ).count()
    free_count = total_numbers - assigned_count
    range_ids = [
        r[0] for r in db.session.query(SMSNumber.range_id)
        .filter(SMSNumber.agent_id == current_user.id, SMSNumber.range_id.isnot(None))
        .distinct().all()
    ]
    ranges = SMDRange.query.filter(SMDRange.id.in_(range_ids)).all() if range_ids else []
    clients = User.query.filter_by(agent_id=current_user.id).all()
    return render_template('admin/agent_my_numbers.html',
        numbers=numbers,
        total_numbers=total_numbers,
        assigned_count=assigned_count,
        free_count=free_count,
        ranges=ranges,
        clients=clients,
        per_page=per_page
    )

@admin_bp.route('/agent/bulk-assign', methods=['POST'])
@login_required
def agent_bulk_assign():
    if not (current_user.is_agent() or current_user.is_admin()):
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))
    number_ids = request.form.getlist('number_ids')
    client_id = request.form.get('client_id', type=int)
    client_payout = request.form.get('client_payout', 0.0, type=float)
    if not number_ids:
        flash('No numbers selected!', 'danger')
        return redirect(url_for('admin.agent_my_numbers'))
    if not client_id:
        flash('Please select a client!', 'danger')
        return redirect(url_for('admin.agent_my_numbers'))
    client = User.query.get(client_id)
    if not client or client.agent_id != current_user.id:
        flash('Invalid client!', 'danger')
        return redirect(url_for('admin.agent_my_numbers'))
    assigned = 0
    skipped = 0
    for nid in number_ids:
        num = SMSNumber.query.get(int(nid))
        if num and num.agent_id == current_user.id:
            if num.client_id and num.client_id != client_id:
                skipped += 1
                continue
            num.client_id = client_id
            num.client_payout = client_payout
            num.status = 'activated'
            num.assigned_at = datetime.utcnow()
            assigned += 1
    db.session.commit()
    msg = f'{assigned} numbers assigned to {client.username} at ${client_payout}/OTP!'
    if skipped > 0:
        msg += f' ({skipped} skipped — already assigned to another client)'
    flash(msg, 'success')
    return redirect(url_for('admin.agent_my_numbers'))

@admin_bp.route('/agent/bulk-unassign', methods=['POST'])
@login_required
def agent_bulk_unassign():
    if not (current_user.is_agent() or current_user.is_admin()):
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))
    number_ids = request.form.getlist('number_ids')
    if not number_ids:
        flash('No numbers selected!', 'danger')
        return redirect(url_for('admin.agent_my_numbers'))
    done = 0
    for nid in number_ids:
        num = SMSNumber.query.get(int(nid))
        if num and num.agent_id == current_user.id:
            num.client_id = None
            num.client_payout = 0.0
            num.status = 'reserved'
            done += 1
    db.session.commit()
    flash(f'{done} numbers unassigned!', 'success')
    return redirect(url_for('admin.agent_my_numbers'))

@admin_bp.route('/agent/return-numbers', methods=['POST'])
@login_required
def agent_return_numbers():
    if not (current_user.is_agent() or current_user.is_admin()):
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))
    number_ids = request.form.getlist('number_ids')
    if not number_ids:
        flash('No numbers selected!', 'danger')
        return redirect(url_for('admin.agent_my_numbers'))
    done = 0
    for nid in number_ids:
        num = SMSNumber.query.get(int(nid))
        if num and num.agent_id == current_user.id:
            num.agent_id = None
            num.client_id = None
            num.client_payout = 0.0
            num.agent_payout = 0.0
            num.status = 'available'
            num.assigned_at = None
            done += 1
    db.session.commit()
    flash(f'{done} numbers returned to range!', 'success')
    return redirect(url_for('admin.agent_my_numbers'))

@admin_bp.route('/agent/download-numbers', methods=['GET', 'POST'])
@login_required
def agent_download_numbers():
    number_ids = request.form.getlist('number_ids')
    if number_ids:
        # Backward-compatible path: specific rows were explicitly selected.
        numbers = SMSNumber.query.filter(
            SMSNumber.id.in_([int(x) for x in number_ids]),
            SMSNumber.agent_id == current_user.id
        ).order_by(SMSNumber.number).all()
    else:
        # No selection needed — export whatever the current filters + SHOW
        # count would display on screen.
        search = request.values.get('search', '')
        frange = request.values.get('frange', '')
        fclient = request.values.get('fclient', '')
        per_page = request.values.get('per_page', 25, type=int)
        query = SMSNumber.query.filter_by(agent_id=current_user.id)
        if search:
            query = query.filter(SMSNumber.number.like(f'%{search}%'))
        if frange:
            try:
                query = query.filter_by(range_id=int(frange))
            except (TypeError, ValueError):
                pass
        if fclient == 'none':
            query = query.filter(SMSNumber.client_id.is_(None))
        elif fclient:
            try:
                query = query.filter_by(client_id=int(fclient))
            except (TypeError, ValueError):
                pass
        query = query.order_by(SMSNumber.number)
        if per_page and per_page != 99999:
            query = query.limit(per_page)
        numbers = query.all()
        if not numbers:
            flash('No numbers found to download.', 'warning')
            return redirect(url_for('admin.agent_my_numbers'))
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Number', 'Range', 'Client', 'Status', 'OTP Price', 'Assigned At'])
    for num in numbers:
        writer.writerow([
            num.number,
            f"+{num.sms_range.prefix} - {num.sms_range.country}" if num.sms_range else '',
            num.client.username if num.client else 'Unassigned',
            num.status,
            num.client_payout,
            num.assigned_at.strftime('%Y-%m-%d %H:%M') if num.assigned_at else ''
        ])
    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=numbers.csv'}
    )

@admin_bp.route('/agent/create-client', methods=['GET', 'POST'])
@login_required
def agent_create_client():
    if not (current_user.is_agent() or current_user.is_admin()):
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))
    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        name = request.form.get('name')
        company = request.form.get('company')
        country = request.form.get('country')
        if not username or not email or not password:
            flash('Username, email, and password are required.', 'danger')
            return redirect(url_for('admin.agent_create_client'))
        if User.query.filter_by(username=username).first():
            flash('Username already exists.', 'danger')
            return redirect(url_for('admin.agent_create_client'))
        if User.query.filter_by(email=email).first():
            flash('Email already registered.', 'danger')
            return redirect(url_for('admin.agent_create_client'))
        client_role = Role.query.filter_by(name='client').first()
        if not client_role:
            flash('Client role not found.', 'danger')
            return redirect(url_for('admin.agent_create_client'))
        client = User(
            username=username,
            email=email,
            role_id=client_role.id,
            name=name,
            company=company,
            country=country,
            agent_id=current_user.id,
            is_active=True
        )
        client.set_password(password)
        client.generate_api_token()
        db.session.add(client)
        db.session.commit()
        ActivityLog.log(
            current_user.id,
            'agent_create_client',
            f'Created client {username}',
            ip_address=request.remote_addr
        )
        flash(f'Client {username} created successfully!', 'success')
        return redirect(url_for('admin.agent_clients'))
    return render_template('admin/agent_create_client.html')

@admin_bp.route('/agent/clients')
@login_required
def agent_clients():
    if not (current_user.is_agent() or current_user.is_admin()):
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))
    page = request.args.get('page', 1, type=int)
    search = request.args.get('search', '')
    query = User.query.filter_by(agent_id=current_user.id)
    if search:
        query = query.filter(
            db.or_(
                User.username.like(f'%{search}%'),
                User.email.like(f'%{search}%'),
                User.name.like(f'%{search}%')
            )
        )
    clients = query.order_by(User.created_at.desc()).paginate(
        page=page, per_page=25, error_out=False
    )
    return render_template('admin/agent_clients.html', clients=clients)