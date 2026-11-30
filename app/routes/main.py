from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash, Response
from flask_login import login_required, current_user
from app import db
from app.models.sms import SMDRange, SMSNumber, SMSCDR
from app.models.activity import News
from app.models.user import User, Role
from datetime import datetime, timedelta
from sqlalchemy import func
import csv
import io

main_bp = Blueprint('main', __name__)


@main_bp.route('/agent/')
@main_bp.route('/agent/dashboard')
@login_required
def dashboard():
    today = datetime.utcnow().date()
    week_ago = today - timedelta(days=7)

    if current_user.is_client():
        cdr_filter = (SMSCDR.client_id == current_user.id)
    else:
        cdr_filter = (SMSCDR.user_id == current_user.id)

    today_sms = SMSCDR.query.filter(
        cdr_filter,
        func.date(SMSCDR.created_at) == today
    ).count()

    week_sms = SMSCDR.query.filter(
        cdr_filter,
        SMSCDR.created_at >= week_ago
    ).count()

    first_of_month = today.replace(day=1)
    month_total = SMSCDR.query.filter(
        cdr_filter,
        SMSCDR.created_at >= first_of_month
    ).count()

    ranges_count = SMDRange.query.filter_by(is_active=True).count()
    numbers_count = SMSNumber.query.filter_by(agent_id=current_user.id).count() if not current_user.is_client() else SMSNumber.query.filter_by(client_id=current_user.id).count()
    clients_count = User.query.filter_by(agent_id=current_user.id).count()
    news = News.query.filter_by(is_active=True).order_by(News.created_at.desc()).limit(5).all()
    recent_clients = User.query.filter_by(agent_id=current_user.id).order_by(User.created_at.desc()).limit(5).all()

    new_accounts_today = User.query.filter(
        User.agent_id == current_user.id,
        func.date(User.created_at) == today
    ).count()

    if current_user.is_client():
        new_numbers_today = SMSNumber.query.filter(
            SMSNumber.client_id == current_user.id,
            func.date(SMSNumber.created_at) == today
        ).count()
    else:
        new_numbers_today = SMSNumber.query.filter(
            SMSNumber.agent_id == current_user.id,
            func.date(SMSNumber.created_at) == today
        ).count()

    chart_data = []
    for i in range(6, -1, -1):
        day = today - timedelta(days=i)
        count = SMSCDR.query.filter(
            cdr_filter,
            func.date(SMSCDR.created_at) == day
        ).count()
        chart_data.append({'date': day.strftime('%Y-%m-%d'), 'count': count})

    return render_template('main/dashboard.html',
        today_sms=today_sms,
        week_sms=week_sms,
        month_total=month_total,
        ranges_count=ranges_count,
        numbers_count=numbers_count,
        clients_count=clients_count,
        news=news,
        recent_clients=recent_clients,
        chart_data=chart_data,
        new_accounts_today=new_accounts_today,
        new_numbers_today=new_numbers_today
    )


@main_bp.route('/agent/SMSRanges')
@login_required
def sms_ranges():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 25, type=int)
    ranges_query = SMDRange.query.filter_by(is_active=True)
    search = request.args.get('search', '')
    if search:
        ranges_query = ranges_query.filter(
            db.or_(
                SMDRange.prefix.like(f'%{search}%'),
                SMDRange.country.like(f'%{search}%')
            )
        )
    ranges = ranges_query.order_by(SMDRange.country).paginate(
        page=page, per_page=per_page, error_out=False
    )
    return render_template('main/sms_ranges.html', ranges=ranges)


@main_bp.route('/agent/SMSTestPanel')
@login_required
def sms_test_panel():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 25, type=int)
    frange = request.args.get('frange', '')

    today = datetime.utcnow().date()

    # Test Panel only shows TODAY's OTPs. This is a display filter only —
    # the underlying SMSCDR rows are never deleted, so CDR Reports and
    # agent/client earnings (which read the same table) are unaffected.
    cdr_query = SMSCDR.query.filter(func.date(SMSCDR.created_at) == today)

    if frange:
        try:
            cdr_query = cdr_query.filter_by(range_id=int(frange))
        except (TypeError, ValueError):
            pass

    cdr_records = cdr_query.order_by(SMSCDR.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    total_sms = SMSCDR.query.filter(func.date(SMSCDR.created_at) == today).count()
    used_range_ids = db.session.query(SMSCDR.range_id).filter(
        func.date(SMSCDR.created_at) == today,
        SMSCDR.range_id.isnot(None)
    ).distinct()
    ranges = SMDRange.query.filter(SMDRange.id.in_(used_range_ids)).order_by(SMDRange.country).all()

    # Left-side "SMS Test Numbers" list — every range this agent (or, for
    # admins, every range) has numbers assigned in, with its dedicated
    # test number / payout / daily limit. Mirrors the reference panel's
    # SMS Test Panel layout, which shows this alongside the live SMS feed.
    test_ranges_query = SMDRange.query
    if not current_user.is_admin():
        agent_range_ids = db.session.query(SMSNumber.range_id).filter(
            SMSNumber.agent_id == current_user.id
        ).distinct()
        test_ranges_query = test_ranges_query.filter(SMDRange.id.in_(agent_range_ids))
    test_ranges = test_ranges_query.order_by(SMDRange.country).all()

    return render_template('main/sms_test_panel.html',
        cdr_records=cdr_records,
        total_sms=total_sms,
        ranges=ranges,
        test_ranges=test_ranges
    )


def _agent_scoped_ranges():
    """Ranges the current agent has numbers in (all ranges for admin)."""
    query = SMDRange.query
    if not current_user.is_admin():
        agent_range_ids = db.session.query(SMSNumber.range_id).filter(
            SMSNumber.agent_id == current_user.id
        ).distinct()
        query = query.filter(SMDRange.id.in_(agent_range_ids))
    return query.order_by(SMDRange.country).all()


@main_bp.route('/agent/SMSRateCard')
@login_required
def sms_rate_card():
    ranges = _agent_scoped_ranges()
    return render_template('main/sms_rate_card.html', ranges=ranges)


@main_bp.route('/agent/NewsMaster')
@login_required
def news_for_clients():
    page = request.args.get('page', 1, type=int)
    news_list = News.query.filter_by(is_active=True).order_by(
        News.created_at.desc()
    ).paginate(page=page, per_page=20, error_out=False)
    return render_template('main/news_for_clients.html', news_list=news_list)


@main_bp.route('/agent/SMSCDRStats')
@login_required
def summary_sms_reports():
    days = request.args.get('days', 7, type=int)
    since = datetime.utcnow().date() - timedelta(days=days - 1)

    query = db.session.query(
        func.date(SMSCDR.created_at).label('day'),
        func.count(SMSCDR.id).label('sms_count'),
        func.sum(SMSCDR.agent_payout).label('total_payout')
    ).filter(func.date(SMSCDR.created_at) >= since)

    if not current_user.is_admin():
        query = query.filter(SMSCDR.user_id == current_user.id)

    daily = query.group_by(func.date(SMSCDR.created_at)).order_by(func.date(SMSCDR.created_at).desc()).all()

    return render_template('main/summary_sms_reports.html', daily=daily, days=days)


@main_bp.route('/agent/SMSRangeStats')
@login_required
def sms_range_stats():
    days = request.args.get('days', 7, type=int)
    since = datetime.utcnow().date() - timedelta(days=days - 1)

    query = db.session.query(
        SMDRange, func.count(SMSCDR.id).label('sms_count'),
        func.sum(SMSCDR.agent_payout).label('total_payout')
    ).join(SMSCDR, SMSCDR.range_id == SMDRange.id).filter(
        func.date(SMSCDR.created_at) >= since
    )
    if not current_user.is_admin():
        query = query.filter(SMSCDR.user_id == current_user.id)

    rows = query.group_by(SMDRange.id).order_by(func.count(SMSCDR.id).desc()).all()
    return render_template('main/sms_range_stats.html', rows=rows, days=days)


@main_bp.route('/agent/SMSNumberStats')
@login_required
def sms_number_stats():
    days = request.args.get('days', 7, type=int)
    since = datetime.utcnow().date() - timedelta(days=days - 1)

    query = db.session.query(
        SMSNumber, func.count(SMSCDR.id).label('sms_count'),
        func.sum(SMSCDR.agent_payout).label('total_payout')
    ).join(SMSCDR, SMSCDR.number_id == SMSNumber.id).filter(
        func.date(SMSCDR.created_at) >= since
    )
    if not current_user.is_admin():
        query = query.filter(SMSCDR.user_id == current_user.id)

    rows = query.group_by(SMSNumber.id).order_by(func.count(SMSCDR.id).desc()).limit(200).all()
    return render_template('main/sms_number_stats.html', rows=rows, days=days)


@main_bp.route('/agent/FailedSMSStats')
@login_required
def failed_sms_stats():
    page = request.args.get('page', 1, type=int)
    query = SMSCDR.query.filter(SMSCDR.status == 'failed')
    if not current_user.is_admin():
        query = query.filter(SMSCDR.user_id == current_user.id)
    records = query.order_by(SMSCDR.created_at.desc()).paginate(
        page=page, per_page=50, error_out=False
    )
    return render_template('main/failed_sms_stats.html', records=records)


@main_bp.route('/agent/MyAssignedNumbers')
@login_required
def client_my_numbers():
    if not current_user.is_client():
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))

    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 25, type=int)
    search = request.args.get('search', '')
    frange = request.args.get('frange', '')

    query = SMSNumber.query.filter_by(client_id=current_user.id)
    if search:
        query = query.filter(SMSNumber.number.like(f'%{search}%'))
    if frange:
        try:
            query = query.filter_by(range_id=int(frange))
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

    total_numbers = SMSNumber.query.filter_by(client_id=current_user.id).count()

    range_ids = db.session.query(SMSNumber.range_id).filter_by(client_id=current_user.id).distinct().all()
    range_ids = [r[0] for r in range_ids]
    ranges = SMDRange.query.filter(SMDRange.id.in_(range_ids)).all() if range_ids else []

    return render_template('main/client_numbers.html',
        numbers=numbers,
        total_numbers=total_numbers,
        per_page=per_page,
        ranges=ranges
    )


@main_bp.route('/agent/DownloadMyAssignedNumbers')
@login_required
def client_download_numbers():
    if not current_user.is_client():
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))

    numbers = SMSNumber.query.filter_by(client_id=current_user.id).all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Number', 'Range', 'OTP Price', 'Status', 'Assigned Date'])

    for num in numbers:
        writer.writerow([
            num.number,
            f"+{num.sms_range.prefix} - {num.sms_range.country}" if num.sms_range else '',
            num.client_payout,
            num.status,
            num.assigned_at.strftime('%Y-%m-%d %H:%M') if num.assigned_at else ''
        ])

    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=my_numbers.csv'}
    )


@main_bp.route('/agent/SMSCDRReports')
@login_required
def sms_cdr_reports():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 25, type=int)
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
    date2 = parse_date(fdate2)
    date2 = date2.replace(hour=23, minute=59, second=59)

    if current_user.is_client():
        cdr_query = SMSCDR.query.filter(
            SMSCDR.client_id == current_user.id,
            SMSCDR.created_at >= date1,
            SMSCDR.created_at <= date2
        )
    else:
        cdr_query = SMSCDR.query.filter(
            SMSCDR.user_id == current_user.id,
            SMSCDR.created_at >= date1,
            SMSCDR.created_at <= date2
        )

    frange = request.args.get('frange', '')
    if frange:
        try:
            cdr_query = cdr_query.filter_by(range_id=int(frange))
        except (TypeError, ValueError):
            pass

    if not current_user.is_client():
        fclient = request.args.get('fclient', '')
        if fclient:
            try:
                cdr_query = cdr_query.filter_by(client_id=int(fclient))
            except (TypeError, ValueError):
                pass

    fnum = request.args.get('fnum', '')
    if fnum:
        cdr_query = cdr_query.join(SMSNumber).filter(SMSNumber.number.like(f'%{fnum}%'))

    cdr_records = cdr_query.order_by(SMSCDR.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    if current_user.is_client():
        totals = db.session.query(
            func.count(SMSCDR.id).label('total_sms'),
            func.sum(SMSCDR.client_payout).label('total_client')
        ).filter(
            SMSCDR.client_id == current_user.id,
            SMSCDR.created_at >= date1,
            SMSCDR.created_at <= date2
        ).first()
    else:
        totals = db.session.query(
            func.count(SMSCDR.id).label('total_sms'),
            func.sum(SMSCDR.agent_payout).label('total_payout'),
            func.sum(SMSCDR.client_payout).label('total_client')
        ).filter(
            SMSCDR.user_id == current_user.id,
            SMSCDR.created_at >= date1,
            SMSCDR.created_at <= date2
        ).first()

    if current_user.is_client():
        used_range_ids = db.session.query(SMSCDR.range_id).filter(
            SMSCDR.client_id == current_user.id,
            SMSCDR.range_id.isnot(None)
        ).distinct()
    else:
        used_range_ids = db.session.query(SMSCDR.range_id).filter(
            SMSCDR.user_id == current_user.id,
            SMSCDR.range_id.isnot(None)
        ).distinct()
    ranges = SMDRange.query.filter(SMDRange.id.in_(used_range_ids)).all()
    clients = User.query.filter_by(agent_id=current_user.id).all() if not current_user.is_client() else []

    return render_template('main/sms_cdr_reports.html',
        cdr_records=cdr_records,
        totals=totals,
        ranges=ranges,
        clients=clients,
        fdate1=fdate1,
        fdate2=fdate2
    )


@main_bp.route('/agent/Clients')
@login_required
def clients():
    if current_user.is_client():
        flash('Access denied!', 'danger')
        return redirect(url_for('main.dashboard'))
    page = request.args.get('page', 1, type=int)
    clients_list = User.query.filter_by(agent_id=current_user.id).order_by(
        User.created_at.desc()
    ).paginate(page=page, per_page=25, error_out=False)
    return render_template('main/clients.html', clients=clients_list)


@main_bp.route('/agent/CreateClient', methods=['GET', 'POST'])
@login_required
def create_client():
    if current_user.is_client():
        flash('Access denied!', 'danger')
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        name = request.form.get('name')
        company = request.form.get('company')
        contact = request.form.get('contact')
        country = request.form.get('country')

        if User.query.filter_by(username=username).first():
            flash('Username already exists!', 'danger')
            return redirect(url_for('main.create_client'))

        if User.query.filter_by(email=email).first():
            flash('Email already exists!', 'danger')
            return redirect(url_for('main.create_client'))

        client_role = Role.query.filter_by(name='client').first()
        new_client = User(
            username=username,
            email=email,
            name=name,
            company=company,
            contact=contact,
            country=country,
            role=client_role,
            agent_id=current_user.id,
            is_active=True
        )
        new_client.set_password(password)
        db.session.add(new_client)
        db.session.commit()
        flash('Client created successfully!', 'success')
        return redirect(url_for('main.clients'))

    return render_template('main/create_client.html')


@main_bp.route('/agent/Profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        if current_user.is_locked:
            flash('This is a protected demo account — editing is disabled.', 'danger')
            return redirect(url_for('main.profile'))
        action = request.form.get('action')
        if action == 'change_password':
            current_password = request.form.get('current_password')
            new_password = request.form.get('new_password')
            confirm_password = request.form.get('confirm_password')
            if not current_user.check_password(current_password):
                flash('Current password is wrong!', 'danger')
            elif new_password != confirm_password:
                flash('New passwords do not match!', 'danger')
            elif len(new_password) < 6:
                flash('Password must be at least 6 characters!', 'danger')
            else:
                current_user.set_password(new_password)
                db.session.commit()
                flash('Password changed successfully!', 'success')
        else:
            current_user.name = request.form.get('name')
            current_user.company = request.form.get('company')
            current_user.email = request.form.get('email')
            current_user.skype = request.form.get('skype')
            current_user.contact = request.form.get('contact')
            current_user.country = request.form.get('country')
            current_user.address = request.form.get('address')
            db.session.commit()
            flash('Profile updated successfully.', 'success')
        return redirect(url_for('main.profile'))
    return render_template('main/profile.html')


@main_bp.route('/agent/MyActivity')
@login_required
def my_activity():
    from app.models.activity import ActivityLog
    page = request.args.get('page', 1, type=int)
    activities = ActivityLog.query.filter_by(user_id=current_user.id).order_by(
        ActivityLog.created_at.desc()
    ).paginate(page=page, per_page=50, error_out=False)
    return render_template('main/my_activity.html', activities=activities)


@main_bp.route('/agent/Notifications')
@login_required
def notifications():
    return render_template('main/notifications.html')


@main_bp.route('/agent/API')
@login_required
def agent_api():
    if current_user.is_client():
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))
    if not current_user.api_token:
        current_user.generate_api_token()
        db.session.commit()
    from app.models.settings import PanelSettings
    settings = PanelSettings.get()
    return render_template('main/agent_api.html', settings=settings)