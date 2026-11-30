import os
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_bcrypt import Bcrypt
from flask_cors import CORS
from config import config

db = SQLAlchemy()
login_manager = LoginManager()
bcrypt = Bcrypt()

def create_app(config_name='default'):
    app = Flask(__name__)
    app.config.from_object(config[config_name])

    db.init_app(app)
    login_manager.init_app(app)
    bcrypt.init_app(app)
    CORS(app)

    login_manager.login_view = 'auth.login'
    login_manager.login_message = None
    login_manager.login_message_category = 'warning'

    from app.models.user import User
    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    from app.routes.auth import auth_bp
    from app.routes.main import main_bp
    from app.routes.admin import admin_bp
    from app.routes.developer import dev_bp
    from app.routes.sms_monitor import monitor_bp
    from app.routes.provider import provider_bp
    from app.routes.billing import billing_bp
    from app.routes.agent_extra import agent_extra_bp
    from app.routes.agent_admin import agent_admin_bp
    from app.routes.panel_settings import panel_settings_bp
    from app.routes.test_panel_admin import test_panel_bp
    from app.routes.api import api_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(dev_bp)
    app.register_blueprint(monitor_bp)
    app.register_blueprint(provider_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(agent_extra_bp)
    app.register_blueprint(agent_admin_bp)
    app.register_blueprint(panel_settings_bp)
    app.register_blueprint(test_panel_bp)
    app.register_blueprint(api_bp, url_prefix='/api')

    with app.app_context():
        db.create_all()

        # ── Lightweight auto-migration ──────────────────────────────────────
        # db.create_all() only creates NEW tables; it won't add new columns to
        # a 'users' table that already exists in production. Add the column
        # here if it's missing, so the admin page-permissions feature works
        # without a manual DB migration step.
        try:
            from sqlalchemy import inspect, text
            inspector = inspect(db.engine)
            existing_cols = [c['name'] for c in inspector.get_columns('users')]
            if 'page_permissions' not in existing_cols:
                db.session.execute(text('ALTER TABLE users ADD COLUMN page_permissions TEXT'))
                db.session.commit()
            if 'is_locked' not in existing_cols:
                db.session.execute(text('ALTER TABLE users ADD COLUMN is_locked BOOLEAN DEFAULT FALSE'))
                db.session.commit()
            if 'is_superadmin' not in existing_cols:
                db.session.execute(text('ALTER TABLE users ADD COLUMN is_superadmin BOOLEAN DEFAULT FALSE'))
                db.session.commit()
                # Backfill: the original seeded 'admin' account becomes the
                # permanent super admin. If it's missing for some reason,
                # fall back to the oldest existing admin-role account so
                # there is always exactly one super admin.
                try:
                    from app.models.user import User as _User
                    original = _User.query.filter_by(username='admin').first()
                    if not original:
                        original = _User.query.filter(_User.role.has(name='admin')).order_by(_User.id.asc()).first()
                    if original:
                        original.is_superadmin = True
                        original.page_permissions = None
                        original.is_active = True
                        db.session.commit()
                except Exception as be:
                    db.session.rollback()
                    print(f'Super admin backfill skipped/failed: {be}')

            # Guarantee a DB-level UNIQUE constraint on username/email so
            # duplicates can never slip through — even under a race condition
            # where two requests pass the application-level check at the
            # same time. If duplicates already exist, this will fail safely
            # and just get skipped (existing dupes must be cleaned up first).
            existing_constraints = {c['name'] for c in inspector.get_unique_constraints('users')}
            existing_indexes = {ix['name'] for ix in inspector.get_indexes('users')}
            has_username_unique = any('username' in c.get('column_names', []) for c in inspector.get_unique_constraints('users')) or \
                                   any('username' in ix.get('column_names', []) and ix.get('unique') for ix in inspector.get_indexes('users'))
            has_email_unique = any('email' in c.get('column_names', []) for c in inspector.get_unique_constraints('users')) or \
                                any('email' in ix.get('column_names', []) and ix.get('unique') for ix in inspector.get_indexes('users'))
            if not has_username_unique:
                try:
                    db.session.execute(text('ALTER TABLE users ADD CONSTRAINT uq_users_username UNIQUE (username)'))
                    db.session.commit()
                except Exception as ce:
                    db.session.rollback()
                    print(f'Could not add UNIQUE constraint on users.username (likely duplicates already exist): {ce}')
            if not has_email_unique:
                try:
                    db.session.execute(text('ALTER TABLE users ADD CONSTRAINT uq_users_email UNIQUE (email)'))
                    db.session.commit()
                except Exception as ce:
                    db.session.rollback()
                    print(f'Could not add UNIQUE constraint on users.email (likely duplicates already exist): {ce}')

            # panel_settings.api_default_records — controls the default
            # "RECORDS TO SHOW" value on the Agent API page, editable from
            # the admin panel.
            if inspector.has_table('panel_settings'):
                ps_cols = [c['name'] for c in inspector.get_columns('panel_settings')]
                if 'api_default_records' not in ps_cols:
                    db.session.execute(text(
                        'ALTER TABLE panel_settings ADD COLUMN api_default_records INTEGER DEFAULT 30'
                    ))
                    db.session.commit()
        except Exception as e:
            db.session.rollback()
            print(f'Auto-migration skipped/failed: {e}')

        from app.models.user import User, Role
        from app.models.sms import AgentRangeLimit
        from app.models.wallet import Wallet, WithdrawalRequest
        from app.models.billing import AgentBankAccount, CreditNote, BillingSettings

        for role_name, display in [
            ('admin', 'Administrator'),
            ('agent', 'Agent'),
            ('client', 'Client'),
            ('developer', 'Developer')
        ]:
            if not Role.query.filter_by(name=role_name).first():
                db.session.add(Role(name=role_name, display_name=display))
        db.session.commit()

        admin_role = Role.query.filter_by(name='admin').first()
        if not User.query.filter_by(username='admin').first():
            admin = User(
                username='admin',
                email='admin@panel.com',
                password_hash=bcrypt.generate_password_hash('admin123').decode('utf-8'),
                role=admin_role,
                is_active=True,
                is_superadmin=True
            )
            db.session.add(admin)
            db.session.commit()
        else:
            # Guarantee the existing 'admin' account is always the super admin,
            # even if the users table already existed before this feature.
            existing_admin = User.query.filter_by(username='admin').first()
            if existing_admin and not existing_admin.is_superadmin:
                existing_admin.is_superadmin = True
                db.session.commit()

        # ── Fixed, locked test/demo client account ──────────────────────────
        # username & password are both "test123". is_locked=True blocks any
        # profile/password edits on this account (enforced in main.profile()).
        client_role = Role.query.filter_by(name='client').first()
        if client_role and not User.query.filter_by(username='test123').first():
            test_client = User(
                username='test123',
                email='test123@panel.local',
                password_hash=bcrypt.generate_password_hash('test123').decode('utf-8'),
                role=client_role,
                name='Test Panel',
                is_active=True,
                is_locked=True
            )
            db.session.add(test_client)
            db.session.commit()

        from app.fetcher import start_all_providers
        start_all_providers(app)

    if os.environ.get('WERKZEUG_RUN_MAIN') != 'true' or not app.debug:
        try:
            from apscheduler.schedulers.background import BackgroundScheduler
            from app.scheduler_jobs import generate_weekly_credit_notes

            scheduler = BackgroundScheduler(daemon=True)
            scheduler.add_job(
                func=lambda: generate_weekly_credit_notes(app),
                trigger='interval',
                hours=24,
                id='weekly_credit_note_job',
                replace_existing=True
            )
            scheduler.start()
        except Exception as e:
            print(f'Scheduler failed to start: {e}')

    return app
