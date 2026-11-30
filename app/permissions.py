"""
Central definition of the Admin-panel page permissions.

Every page under the red "Admin Panel" sidebar section has a unique key here.
When an admin account is created/edited from Users → Create/Edit, the creator
can tick which of these pages the new admin is allowed to use. If an admin's
permission list is left as None (unset), that account keeps full access to
everything — this preserves behaviour for the original superadmin account and
any admin created before this feature existed.
"""
import json
from functools import wraps
from flask import flash, redirect, url_for
from flask_login import current_user

# (key, label) — order here controls the order shown on the Create/Edit User form.
PAGE_PERMISSIONS = [
    ('overview',         'Overview'),
    ('users',            'Users'),
    ('create_agent',     'Create Agent'),
    ('create_test_panel','Create Test Panel'),
    ('ranges',           'Ranges'),
    ('numbers',          'All Numbers'),
    ('agent_limits',     'Range Limits'),
    ('add_to_agent',     'Add to Agent'),
    ('agent_otp_stats',  'Agent OTP Stats'),
    ('cdr',              'CDR'),
    ('logs',             'Logs'),
    ('news',             'News'),
    ('sms_monitor',      'SMS Monitor'),
    ('providers',        'Providers'),
    ('system_logs',      'System Logs'),
    ('otp_logs',         'OTP Logs'),
    ('bank_accounts',    'Bank Accounts'),
    ('payment_requests', 'Payment Requests'),
    ('credit_notes',     'Credit Notes'),
    ('agent_balances',   'Agent Balances'),
    ('panel_logo',       'Panel Logo'),
    ('developer_tools',  'Developer Tools'),
]

PAGE_PERMISSION_KEYS = [k for k, _ in PAGE_PERMISSIONS]


def page_required(key):
    """Route decorator: blocks access unless current_user.can_access_page(key) is True."""
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated or not current_user.can_access_page(key):
                flash('You do not have permission to access that page.', 'danger')
                return redirect(url_for('main.dashboard'))
            return f(*args, **kwargs)
        return wrapped
    return decorator


def parse_permissions(raw):
    """Turn a stored JSON string into a list, or None if unrestricted/invalid."""
    if not raw:
        return None
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return data
    except Exception:
        pass
    return None
