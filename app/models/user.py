from app import db
from flask_login import UserMixin
from datetime import datetime, timedelta
import secrets
import string

class Role(db.Model):
    __tablename__ = 'roles'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)
    display_name = db.Column(db.String(100), nullable=False)
    permissions = db.Column(db.Text)  # JSON string of permissions

    users = db.relationship('User', backref='role', lazy='dynamic')

    def __repr__(self):
        return f'<Role {self.name}>'

    def has_permission(self, permission):
        if not self.permissions:
            return False
        import json
        perms = json.loads(self.permissions)
        return permission in perms

class User(UserMixin, db.Model):
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role_id = db.Column(db.Integer, db.ForeignKey('roles.id'))
    is_active = db.Column(db.Boolean, default=True)
    api_token = db.Column(db.String(64), unique=True)

    # Profile fields
    name = db.Column(db.String(100))
    company = db.Column(db.String(100))
    address = db.Column(db.Text)
    country = db.Column(db.String(100))
    skype = db.Column(db.String(100))
    contact = db.Column(db.String(50))

    # Agent specific
    agent_id = db.Column(db.Integer, db.ForeignKey('users.id'))  # Parent agent for clients
    clients = db.relationship('User', backref=db.backref('agent', remote_side=[id]), lazy='dynamic')

    # Stats
    sms_limit = db.Column(db.BigInteger, default=0)
    sms_count = db.Column(db.Integer, default=0)

    # Admin page permissions (JSON list of page keys, e.g. '["users","ranges"]').
    # NULL/empty means unrestricted full access (default for the original superadmin
    # and any admin created before this feature existed).
    page_permissions = db.Column(db.Text)

    # If True, this account's own Profile/password/username can never be edited
    # by anyone logged in as this user (used for shared demo/test accounts).
    is_locked = db.Column(db.Boolean, default=False)

    # If True, this is THE super admin account. No other admin — no matter
    # what page permissions they have — may ever edit, delete, deactivate,
    # or change the password of this account from the Users pages. Only the
    # super admin can edit their own profile, and even then their role/
    # permissions/active-status can never be downgraded (enforced in
    # app/routes/admin.py). This flag itself is never exposed on any form,
    # so it can't be granted or removed through the UI.
    is_superadmin = db.Column(db.Boolean, default=False)

    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    last_login = db.Column(db.DateTime)
    login_attempts = db.Column(db.Integer, default=0)
    locked_until = db.Column(db.DateTime)

    def __repr__(self):
        return f'<User {self.username}>'

    def set_password(self, password):
        from app import bcrypt
        self.password_hash = bcrypt.generate_password_hash(password).decode('utf-8')

    def check_password(self, password):
        from app import bcrypt
        return bcrypt.check_password_hash(self.password_hash, password)

    def generate_api_token(self):
        # Clean alphanumeric token (letters + digits only). secrets.token_urlsafe()
        # can legitimately start with '-' or '_' since both are part of its output
        # alphabet, which users mistake for a bullet/dash and accidentally strip
        # when copying. Using a plain letters+digits alphabet avoids that entirely.
        alphabet = string.ascii_letters + string.digits
        self.api_token = ''.join(secrets.choice(alphabet) for _ in range(43))
        return self.api_token

    def is_super_admin(self):
        return bool(self.is_superadmin)

    def is_admin(self):
        return self.role and self.role.name == 'admin'

    def is_agent(self):
        return self.role and self.role.name == 'agent'

    def is_client(self):
        return self.role and self.role.name == 'client'

    def is_developer(self):
        return self.role and self.role.name in ('developer', 'admin')

    def get_page_permission_list(self):
        """Returns a list of allowed page keys, or None if this admin is unrestricted."""
        if not self.page_permissions:
            return None
        import json
        try:
            data = json.loads(self.page_permissions)
            if isinstance(data, list):
                return data
        except Exception:
            pass
        return None

    def can_access_page(self, key):
        """Only meaningful for admin-role accounts; everyone else is unaffected.
        The super admin always has full access, no matter what — a
        page_permissions list should never be able to hide a page from
        them, even if one ends up set on their account by mistake."""
        if self.is_super_admin():
            return True
        if not self.is_admin():
            return True
        perms = self.get_page_permission_list()
        if perms is None:
            return True
        return key in perms

    def has_any_admin_access(self):
        """True if this admin can see at least one page in the Admin Panel section."""
        if self.is_super_admin():
            return True
        if not self.is_admin():
            return False
        perms = self.get_page_permission_list()
        if perms is None:
            return True
        return len(perms) > 0

    def get_sms_stats(self):
        from app.models.sms import SMSCDR
        today = datetime.utcnow().date()
        week_ago = today - timedelta(days=7)
        month_ago = today - timedelta(days=30)

        stats = {
            'today': SMSCDR.query.filter(
                SMSCDR.user_id == self.id,
                db.func.date(SMSCDR.created_at) == today
            ).count(),
            'week': SMSCDR.query.filter(
                SMSCDR.user_id == self.id,
                SMSCDR.created_at >= week_ago
            ).count(),
            'month': SMSCDR.query.filter(
                SMSCDR.user_id == self.id,
                SMSCDR.created_at >= month_ago
            ).count(),
            'total': SMSCDR.query.filter_by(user_id=self.id).count()
        }
        return stats

    def to_dict(self):
        return {
            'id': self.id,
            'username': self.username,
            'email': self.email,
            'name': self.name,
            'company': self.company,
            'country': self.country,
            'role': self.role.name if self.role else None,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }
