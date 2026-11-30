from flask import Blueprint, render_template, redirect, url_for, request, flash, session, current_app
from flask_login import login_user, logout_user, login_required, current_user
from app import db
from app.models.user import User
from app.models.activity import ActivityLog
from datetime import datetime, timedelta
from functools import wraps
import re
import random

auth_bp = Blueprint('auth', __name__)

# The two captcha numbers travel as plain hidden fields inside the same form
# the user submits. Verification only ever looks at what's in that one
# request — no session, no signed/expiring token, nothing that can fall out
# of sync between page-load and submit. Whatever numbers are on screen are
# exactly the numbers checked against, always, no matter how the page was
# reached (fresh load, restored tab, cached copy, anything).
def _new_captcha():
    num1 = random.randint(1, 9)
    num2 = random.randint(1, 9)
    return num1, num2

def _render_login(**context):
    resp = current_app.make_response(render_template('auth/login.html', **context))
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp

# Rate limiting decorator
def rate_limit(max_attempts=5, window=300):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            ip = request.remote_addr
            key = f'login_attempts:{ip}'

            # Simple in-memory rate limiting
            if not hasattr(rate_limit, 'attempts'):
                rate_limit.attempts = {}

            now = datetime.utcnow()
            if key in rate_limit.attempts:
                attempts, first_attempt = rate_limit.attempts[key]
                if now - first_attempt < timedelta(seconds=window):
                    if attempts >= max_attempts:
                        flash('Too many login attempts. Please try again later.', 'danger')
                        return redirect(url_for('auth.login'))
                    # Increment counter for this attempt
                    rate_limit.attempts[key] = (attempts + 1, first_attempt)
                else:
                    # Window expired — reset counter
                    rate_limit.attempts[key] = (1, now)
            else:
                rate_limit.attempts[key] = (1, now)

            return f(*args, **kwargs)
        return decorated_function
    return decorator

@auth_bp.route('/')
def index():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    return redirect(url_for('auth.login'))

@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        captcha = request.form.get('capt', '')
        form_num1 = request.form.get('captcha_num1', '')
        form_num2 = request.form.get('captcha_num2', '')

        # Validate required fields
        if not username or not password:
            flash('Please enter both username and password.', 'danger')
            return redirect(url_for('auth.login'))

        # Verify captcha — purely self-contained within this one submission,
        # so it can never fall out of sync with what was displayed.
        captcha_ok = False
        try:
            captcha_ok = (int(form_num1) + int(form_num2)) == int(captcha)
        except (ValueError, TypeError):
            captcha_ok = False

        if not captcha_ok:
            flash('Incorrect captcha answer. Please try again.', 'danger')
            return redirect(url_for('auth.login'))

        # Find user
        user = User.query.filter_by(username=username).first()

        if user and user.check_password(password):
            if not user.is_active:
                flash('Your account has been deactivated.', 'warning')
                return redirect(url_for('auth.login'))

            # Ensure api_token exists
            if not user.api_token:
                user.generate_api_token()

            # Reset login attempts
            user.login_attempts = 0
            user.locked_until = None
            user.last_login = datetime.utcnow()
            db.session.commit()

            # Log activity
            ActivityLog.log(
                user.id,
                'login',
                f'User logged in',
                ip_address=request.remote_addr,
                user_agent=request.user_agent.string
            )

            login_user(user, remember=False)
            session.permanent = False

            flash(f'Welcome {user.username}!', 'success')

            # Redirect to next page or dashboard
            next_page = request.args.get('next')
            if next_page and next_page.startswith('/'):
                return redirect(next_page)
            return redirect(url_for('main.dashboard'))

        else:
            # Handle failed login — attempts are still counted for the admin
            # stats view, but the account is never locked out.
            if user:
                user.login_attempts += 1
                db.session.commit()
            flash('Invalid username or password.', 'danger')
            return redirect(url_for('auth.login'))

    # Plain GET — always a brand new captcha, and (since this is a fresh GET,
    # not a re-render of a POST) refreshing the page here never resubmits
    # anything and never repeats an old error message.
    num1, num2 = _new_captcha()
    return _render_login(captcha_num1=num1, captcha_num2=num2)

@auth_bp.route('/logout')
@login_required
def logout():
    ActivityLog.log(
        current_user.id,
        'logout',
        f'User logged out',
        ip_address=request.remote_addr
    )
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('auth.login'))

@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        password_confirm = request.form.get('password_confirm', '')

        # Validation
        errors = []

        if len(username) < 6:
            errors.append('Username must be at least 6 characters.')
        if not re.match(r'^[A-Za-z0-9_]+$', username):
            errors.append('Username can only contain letters, numbers, and underscores.')

        if not re.match(r'^[\w\.-]+@[\w\.-]+\.\w+$', email):
            errors.append('Please enter a valid email address.')

        if len(password) < 6:
            errors.append('Password must be at least 6 characters.')
        if password != password_confirm:
            errors.append('Passwords do not match.')

        if User.query.filter_by(username=username).first():
            errors.append('Username already exists.')

        if User.query.filter_by(email=email).first():
            errors.append('Email already registered.')

        if errors:
            for error in errors:
                flash(error, 'danger')
            return render_template('auth/register.html')

        # Create user
        from app.models.user import Role
        client_role = Role.query.filter_by(name='client').first()

        # إذا ما وجد role، أنشئه
        if not client_role:
            client_role = Role(
                name='client',
                display_name='Client',
                permissions='[]'
            )
            db.session.add(client_role)
            db.session.commit()

        user = User(
            username=username,
            email=email,
            role_id=client_role.id,
            is_active=True
        )
        user.set_password(password)
        user.generate_api_token()

        db.session.add(user)
        db.session.commit()

        ActivityLog.log(
            user.id,
            'register',
            f'New user registered',
            ip_address=request.remote_addr
        )

        flash('Registration successful! Please log in.', 'success')
        return redirect(url_for('auth.login'))

    return render_template('auth/register.html')

# Error handlers
@auth_bp.app_errorhandler(401)
def unauthorized(e):
    return redirect(url_for('auth.login', next=request.path))

@auth_bp.app_errorhandler(403)
def forbidden(e):
    flash('You do not have permission to access this page.', 'danger')
    return redirect(url_for('main.dashboard'))

@auth_bp.app_errorhandler(404)
def not_found(e):
    return render_template('errors/404.html'), 404

@auth_bp.app_errorhandler(500)
def server_error(e):
    db.session.rollback()
    flash('An internal error occurred. Please try again later.', 'danger')
    return redirect(url_for('main.dashboard'))
