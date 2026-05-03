"""
routes/images.py — API for listing image captures stored by the ESP32.

GET  /api/images/                  list captures (paginated, filterable by date / submeter)
GET  /api/images/latest            most recent capture
GET  /api/images/<id>              single capture detail
DELETE /api/images/<id>            admin: delete a capture record (file stays on disk)
"""

from flask import Blueprint, request, jsonify
from database import db, ImageCapture
from auth_utils import login_required

images_bp = Blueprint('images', __name__)


@images_bp.route('/', methods=['GET'])
@login_required
def list_images(current_user):
    submeter_id = request.args.get('submeter_id', type=int)
    date_str    = request.args.get('date')          # YYYY-MM-DD
    page        = max(1, request.args.get('page', 1, type=int))
    per_page    = min(50, request.args.get('per_page', 20, type=int))

    query = ImageCapture.query
    if submeter_id:
        query = query.filter_by(submeter_id=submeter_id)
    if date_str:
        from datetime import datetime
        try:
            day = datetime.strptime(date_str, '%Y-%m-%d')
            next_day = day.replace(hour=23, minute=59, second=59)
            query = query.filter(
                ImageCapture.captured_at >= day,
                ImageCapture.captured_at <= next_day,
            )
        except ValueError:
            return jsonify({'error': 'Invalid date format — use YYYY-MM-DD'}), 400

    total   = query.count()
    records = (query
               .order_by(ImageCapture.captured_at.desc())
               .offset((page - 1) * per_page)
               .limit(per_page)
               .all())

    return jsonify({
        'total':    total,
        'page':     page,
        'per_page': per_page,
        'data':     [r.to_dict() for r in records],
    }), 200


@images_bp.route('/latest', methods=['GET'])
@login_required
def latest_image(current_user):
    submeter_id = request.args.get('submeter_id', type=int)
    query = ImageCapture.query
    if submeter_id:
        query = query.filter_by(submeter_id=submeter_id)
    record = query.order_by(ImageCapture.captured_at.desc()).first()
    if not record:
        return jsonify({'error': 'No captures yet'}), 404
    return jsonify(record.to_dict()), 200


@images_bp.route('/<int:image_id>', methods=['GET'])
@login_required
def get_image(image_id, current_user):
    record = ImageCapture.query.get_or_404(image_id)
    return jsonify(record.to_dict()), 200


@images_bp.route('/<int:image_id>', methods=['DELETE'])
@login_required
def delete_image(image_id, current_user):
    if not current_user.is_admin:
        return jsonify({'error': 'Admin required'}), 403
    record = ImageCapture.query.get_or_404(image_id)
    db.session.delete(record)
    db.session.commit()
    return jsonify({'message': 'Deleted'}), 200
