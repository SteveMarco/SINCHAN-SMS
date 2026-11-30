from flask import Blueprint, redirect, url_for, flash, request
from flask_login import login_required, current_user
from app import db
from app.models.user import User
from app.models.sms import SMSNumber
from app.models.activity import ActivityLog

agent_extra_bp = Blueprint('agent_extra', __name__)


@agent_extra_bp.route('/agent/delete-client/<int:client_id>', methods=['POST'])
@login_required
def delete_client(client_id):
    if not (current_user.is_agent() or current_user.is_admin()):
        flash('Access denied.', 'danger')
        return redirect(url_for('main.dashboard'))

    client = User.query.get_or_404(client_id)

    if client.agent_id != current_user.id and not current_user.is_admin():
        flash('Access denied.', 'danger')
        return redirect(url_for('admin.agent_clients'))

    numbers = SMSNumber.query.filter_by(client_id=client.id).all()
    count = 0
    for num in numbers:
        num.client_id = None
        num.client_payout = 0.0
        num.status = 'reserved'
        count += 1

    username = client.username
    db.session.delete(client)
    db.session.commit()

    ActivityLog.log(
        current_user.id,
        'agent_delete_client',
        f'Deleted client {username}, {count} number(s) returned to pool',
        ip_address=request.remote_addr
    )

    flash(f'Client {username} deleted. {count} number(s) returned to your pool.', 'success')
    return redirect(url_for('admin.agent_clients'))
