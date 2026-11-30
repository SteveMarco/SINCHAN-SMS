from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from flask_login import login_required, current_user
from app import db
from app.models.provider import Provider, OTPLog
from app.fetcher import start_provider, stop_provider, is_running
from functools import wraps
from app.permissions import page_required
from datetime import datetime
import re

provider_bp = Blueprint('provider', __name__)

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_admin():
            flash('Access denied!', 'danger')
            return redirect(url_for('main.dashboard'))
        return f(*args, **kwargs)
    return decorated

BUILTIN_PANELS = {
    "ChoiceSMS":   {"url": "http://51.77.52.79/ints",         "ptype": "ints"},
    "FlynSMS":     {"url": "http://91.232.105.47/ints",       "ptype": "ints"},
    "Gaza":        {"url": "http://144.217.71.192/ints",      "ptype": "ints"},
    "GoatPanel":   {"url": "http://167.114.117.67/ints",      "ptype": "ints"},
    "HADI_SMS":    {"url": "http://2.59.169.96/ints",         "ptype": "ints"},
    "ImsPanel":    {"url": "https://www.imssms.org",          "ptype": "ims"},
    "KmSms":       {"url": "http://54.36.173.235/ints",       "ptype": "ints"},
    "Konekta":     {"url": "https://konektapremium.net",      "ptype": "konekta"},
    "MsiSMS":      {"url": "http://145.239.130.45/ints",      "ptype": "ints"},
    "NumberPanel": {"url": "http://51.89.99.105/NumberPanel", "ptype": "numberpanel"},
    "ProofSMS":    {"url": "http://217.182.195.194/ints",     "ptype": "proofsms"},
    "PurplePanel": {"url": "http://85.195.94.50/sms",         "ptype": "standard"},
    "RoxySMS":     {"url": "http://www.roxysms.net",          "ptype": "roxy"},
    "Seven1Tel":   {"url": "http://94.23.120.156/ints",       "ptype": "ints"},
    "SharkSMS":    {"url": "http://65.109.111.158/ints",      "ptype": "ints"},
    "TrueSMS":     {"url": "https://truesms.net",             "ptype": "standard"},
    "VoiceGate":   {"url": "http://51.89.7.175/sms",          "ptype": "voicegate"},
    "Wolf":        {"url": "http://213.32.24.208/ints",       "ptype": "ints"},
    "GreenSMS":    {"url": "http://139.99.9.4/ints",          "ptype": "ints"},
    "FireSMS":     {"url": "http://54.39.104.241/ints",       "ptype": "ints"},
    "SniperPanel": {"url": "http://135.125.222.224/ints",     "ptype": "ints"},
    "MAIT":        {"url": "http://168.119.13.175/ints",      "ptype": "ints"},
    "TimeSMS":     {"url": "https://www.timesms.org",         "ptype": "timesms"},
    "Universal (Auto-Detect Any Panel)": {
        "url": "", "ptype": "auto",
        "label": "🌐 Universal / Auto-Detect — works with any panel's API (put API URL in Panel URL, API key in Password)"
    },
}

@provider_bp.route('/admin/providers', methods=['GET', 'POST'])
@login_required
@admin_required
@page_required('providers')
def providers():
    from app.models.settings import PanelSettings
    from app.models.activity import ActivityLog

    settings = PanelSettings.get()

    if request.method == 'POST' and request.form.get('form_type') == 'api_records':
        try:
            value = int(request.form.get('api_default_records', 30))
        except (TypeError, ValueError):
            value = 30
        value = max(1, min(value, 500))
        settings.api_default_records = value
        db.session.commit()
        ActivityLog.log(current_user.id, 'update_api_settings',
                        f'Updated default Records to Show: {value}',
                        ip_address=request.remote_addr)
        flash('API settings updated successfully.', 'success')
        return redirect(url_for('provider.providers'))

    all_providers = Provider.query.order_by(Provider.created_at.desc()).all()
    return render_template('admin/providers.html',
        providers=all_providers,
        builtin_panels=BUILTIN_PANELS,
        is_running=is_running,
        settings=settings
    )

@provider_bp.route('/admin/providers/add', methods=['GET', 'POST'])
@login_required
@admin_required
@page_required('providers')
def add_provider():
    if request.method == 'POST':
        name           = request.form.get('name')
        url            = request.form.get('url')
        ptype          = request.form.get('ptype')
        username       = request.form.get('username')
        password       = request.form.get('password')
        fetch_interval = int(request.form.get('fetch_interval', 10))

        if Provider.query.filter_by(name=name).first():
            flash('Provider name already exists!', 'danger')
            return redirect(url_for('provider.add_provider'))

        p = Provider(
            name=name,
            url=url,
            ptype=ptype,
            username=username,
            password=password,
            fetch_interval=fetch_interval,
            is_active=True
        )
        db.session.add(p)
        db.session.commit()

        from flask import current_app
        start_provider(current_app._get_current_object(), p.id)
        flash(f'Provider {name} added and started!', 'success')
        return redirect(url_for('provider.providers'))

    builtin_name = request.args.get('builtin', '')
    builtin_data = BUILTIN_PANELS.get(builtin_name, {})
    return render_template('admin/provider_add.html',
        builtin_name=builtin_name,
        builtin_data=builtin_data,
        builtin_panels=BUILTIN_PANELS
    )

@provider_bp.route('/admin/providers/<int:provider_id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
@page_required('providers')
def edit_provider(provider_id):
    p = Provider.query.get_or_404(provider_id)
    if request.method == 'POST':
        p.username       = request.form.get('username')
        p.password       = request.form.get('password')
        p.fetch_interval = int(request.form.get('fetch_interval', 10))
        db.session.commit()

        if is_running(provider_id):
            stop_provider(provider_id)
            from flask import current_app
            start_provider(current_app._get_current_object(), provider_id)

        flash(f'Provider {p.name} updated!', 'success')
        return redirect(url_for('provider.providers'))

    return render_template('admin/provider_edit.html', provider=p)

@provider_bp.route('/admin/providers/<int:provider_id>/delete', methods=['POST'])
@login_required
@admin_required
@page_required('providers')
def delete_provider(provider_id):
    p = Provider.query.get_or_404(provider_id)
    stop_provider(provider_id)
    OTPLog.query.filter_by(provider_id=provider_id).delete()
    db.session.delete(p)
    db.session.commit()
    flash(f'Provider {p.name} deleted!', 'success')
    return redirect(url_for('provider.providers'))

@provider_bp.route('/admin/providers/<int:provider_id>/toggle', methods=['POST'])
@login_required
@admin_required
@page_required('providers')
def toggle_provider(provider_id):
    p = Provider.query.get_or_404(provider_id)
    if is_running(provider_id):
        stop_provider(provider_id)
        p.is_active = False
        db.session.commit()
        return jsonify({'status': 'stopped'})
    else:
        p.is_active = True
        db.session.commit()
        from flask import current_app
        start_provider(current_app._get_current_object(), provider_id)
        return jsonify({'status': 'started'})

@provider_bp.route('/admin/providers/<int:provider_id>/backfill', methods=['GET', 'POST'])
@login_required
@admin_required
@page_required('providers')
def backfill_provider(provider_id):
    p = Provider.query.get_or_404(provider_id)

    if request.method == 'POST':
        date_from = request.form.get('date_from')
        date_to   = request.form.get('date_to')
        if not date_from or not date_to:
            flash('তারিখ দুটোই দিতে হবে।', 'danger')
            return redirect(url_for('provider.backfill_provider', provider_id=provider_id))

        import panel_fetchers as pf
        from app.fetcher import _detect_otp, _save_otp
        from flask import current_app
        import html as _html

        date_range = pf.dates_for_range(date_from, date_to)
        ptype = p.ptype

        try:
            if ptype == 'ints':
                session_info = pf.ints_login(p.name, p.username, p.password, p.url)
            elif ptype == 'ims':
                session_info = pf.ims_login(p.username, p.password, p.url)
            elif ptype == 'konekta':
                session_info = pf.konekta_login(p.username, p.password)
            elif ptype == 'standard':
                session_info = pf.panel_login(p.name, p.username, p.password, p.url)
            elif ptype == 'timesms':
                session_info = pf.timesms_login(p.name, p.username, p.password, p.url)
            elif ptype in ('roxy', 'voicegate', 'numberpanel', 'proofsms', 'sniper'):
                session_info = pf.new_panel_login(p.name, p.username, p.password, p.url)
            elif ptype in ('auto', 'universal'):
                session_info = pf.auto_login(p.name, p.username, p.password, p.url)
            else:
                session_info = pf.ints_login(p.name, p.username, p.password, p.url)
        except Exception as e:
            flash(f'লগইন ব্যর্থ: {e}', 'danger')
            return redirect(url_for('provider.backfill_provider', provider_id=provider_id))

        try:
            if ptype == 'ints':
                rows = pf.ints_fetch(p.name, session_info, p.url, date_range=date_range)
            elif ptype == 'ims':
                rows = pf.ims_fetch(session_info, p.url, date_range=date_range)
            elif ptype == 'konekta':
                rows = pf.konekta_fetch(session_info, date_range=date_range)
            elif ptype == 'standard':
                rows = pf.panel_fetch(session_info, p.url, date_range=date_range)
            elif ptype == 'timesms':
                rows = pf.timesms_fetch(p.name, session_info, p.url, date_range=date_range)
            elif ptype in ('roxy', 'voicegate', 'numberpanel', 'proofsms', 'sniper'):
                rows = pf.new_panel_fetch(p.name, session_info, p.url, date_range=date_range)
            elif ptype in ('auto', 'universal'):
                # Auto/Universal providers are plain API-key polls — the
                # provider's own API decides what it returns, there's no
                # standard date-filter param to request a past window with.
                # This still runs a live pull and saves whatever comes back.
                rows = pf.auto_fetch(p.name, session_info, p.url)
            else:
                rows = pf.ints_fetch(p.name, session_info, p.url, date_range=date_range)
        except Exception as e:
            flash(f'ডেটা আনতে ব্যর্থ: {e}', 'danger')
            return redirect(url_for('provider.backfill_provider', provider_id=provider_id))

        if rows is None:
            flash(f'{p.name}: সেশন এক্সপায়ার — আবার চেষ্টা করুন।', 'danger')
            return redirect(url_for('provider.backfill_provider', provider_id=provider_id))

        saved, skipped = 0, 0
        app_obj = current_app._get_current_object()
        for row in rows:
            if isinstance(row, dict):
                num = str(row.get("number", ""))
                cli = str(row.get("cli", ""))
                sms = str(row.get("sms", ""))
            elif isinstance(row, list) and len(row) >= 3:
                num = str(row[2])
                cli = str(row[3]) if len(row) > 3 else ""
                sms = str(row[5]) if len(row) > 5 else (str(row[4]) if len(row) > 4 else "")
            else:
                continue
            if not num:
                continue
            otp = _detect_otp(sms)
            if not otp:
                skipped += 1
                continue

            before = OTPLog.query.filter_by(number=re.sub(r"\D", "", num), otp=otp).first()
            _save_otp(app_obj, provider_id, num, otp, cli, _html.unescape(sms[:200]))
            if before is None:
                saved += 1
            else:
                skipped += 1

        flash(f'{p.name}: {date_from} থেকে {date_to} পর্যন্ত — {len(rows)} টি row পাওয়া গেছে, '
              f'{saved} টি নতুন OTP সেভ হয়েছে, {skipped} টি skip/duplicate।', 'success')
        return redirect(url_for('provider.otp_logs'))

    return render_template('admin/provider_backfill.html', provider=p)


@provider_bp.route('/admin/otp-logs')
@login_required
@admin_required
@page_required('otp_logs')
def otp_logs():
    page = request.args.get('page', 1, type=int)
    logs = OTPLog.query.order_by(OTPLog.received_at.desc()).paginate(
        page=page, per_page=50, error_out=False
    )
    all_providers = Provider.query.order_by(Provider.name).all()
    return render_template('admin/otp_logs.html', logs=logs, providers=all_providers)

@provider_bp.route('/admin/otp-logs/clear', methods=['POST'])
@login_required
@admin_required
@page_required('otp_logs')
def clear_otp_logs():
    from app.models.sms import SMSCDR
    from datetime import timedelta

    provider_id = request.form.get('provider_id', type=int)
    date_from   = request.form.get('date_from')
    date_to     = request.form.get('date_to')

    query = OTPLog.query
    if provider_id:
        query = query.filter_by(provider_id=provider_id)
    if date_from:
        query = query.filter(OTPLog.received_at >= datetime.strptime(date_from, "%Y-%m-%d"))
    if date_to:
        query = query.filter(OTPLog.received_at < datetime.strptime(date_to, "%Y-%m-%d") + timedelta(days=1))

    if not provider_id and not date_from and not date_to:
        flash('অন্তত একটা ফিল্টার (Provider বা তারিখ) দিন — নাহলে সব OTP মুছে যাবে না, safety এর জন্য।', 'danger')
        return redirect(url_for('provider.otp_logs'))

    logs = query.all()
    count = len(logs)
    for l in logs:
        # Same-timestamp match — _save_otp always stamps OTPLog.received_at
        # and SMSCDR.created_at with the exact same value, so this removes
        # the matching Test Panel / CDR row too.
        SMSCDR.query.filter_by(
            destination=l.number, message=l.message, created_at=l.received_at
        ).delete()
        db.session.delete(l)
    db.session.commit()

    flash(f'{count} টি OTP entry মুছে ফেলা হয়েছে (OTP Logs + Test Panel/CDR থেকেও)।', 'success')
    return redirect(url_for('provider.otp_logs'))

@provider_bp.route('/agent/otp-inbox')
@login_required
def otp_inbox():
    page = request.args.get('page', 1, type=int)
    if current_user.is_admin():
        logs = OTPLog.query.order_by(OTPLog.received_at.desc()).paginate(
            page=page, per_page=50, error_out=False
        )
    else:
        logs = OTPLog.query.filter_by(user_id=current_user.id).order_by(
            OTPLog.received_at.desc()
        ).paginate(page=page, per_page=50, error_out=False)
    return render_template('main/otp_inbox.html', logs=logs)

@provider_bp.route('/api/otp-inbox')
@login_required
def otp_inbox_api():
    if current_user.is_admin():
        logs = OTPLog.query.order_by(OTPLog.received_at.desc()).limit(50).all()
    else:
        logs = OTPLog.query.filter_by(user_id=current_user.id).order_by(
            OTPLog.received_at.desc()
        ).limit(50).all()
    return jsonify([{
        'id':          l.id,
        'number':      l.number,
        'otp':         l.otp,
        'sender':      l.sender,
        'message':     l.message,
        'received_at': l.received_at.strftime('%Y-%m-%d %H:%M:%S')
    } for l in logs])