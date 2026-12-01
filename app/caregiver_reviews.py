"""Resumen calculado desde las reseñas visibles, sin contadores paralelos."""
from sqlalchemy import func, select

from app import models


async def visible_review_summaries(db, profile_ids):
    if not profile_ids:
        return {}
    review = models.CaregiverReview
    rows = await db.execute(select(
        review.caregiver_id, func.count(review.id), func.avg(review.rating),
    ).where(review.caregiver_id.in_(profile_ids), review.hidden.is_(False))
      .group_by(review.caregiver_id))
    return {profile_id: (count, float(rating)) for profile_id, count, rating in rows}
