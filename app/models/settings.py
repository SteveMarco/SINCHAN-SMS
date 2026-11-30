from app import db
from datetime import datetime


class PanelSettings(db.Model):
    """Singleton row (id is always 1) holding panel-wide settings like the logo."""
    __tablename__ = 'panel_settings'

    id = db.Column(db.Integer, primary_key=True)
    logo_filename = db.Column(db.String(255))
    logo_mime = db.Column(db.String(100))
    logo_data = db.Column(db.LargeBinary)
    api_default_records = db.Column(db.Integer, default=30)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @staticmethod
    def get():
        settings = PanelSettings.query.get(1)
        if not settings:
            settings = PanelSettings(id=1)
            db.session.add(settings)
            db.session.commit()
        return settings
