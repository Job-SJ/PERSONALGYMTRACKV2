from collections import Counter, defaultdict
from datetime import timedelta
from math import isfinite

from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from .models import Bodyweight, HevyRecord


def valid_number(value, ceiling):
    return type(value) in (int, float) and 0 < value <= ceiling and isfinite(value)


def workout_minutes(workout):
    try:
        end = parse_datetime(workout.payload.get("end_time") or "")
        if end and timezone.is_aware(end) and end >= workout.occurred:
            return round((end - workout.occurred).total_seconds() / 60)
    except (ValueError, TypeError):
        pass
    return None


def bodyweights(user, include_hevy=True):
    points = {}
    if include_hevy:
        for record in HevyRecord.objects.filter(user=user, kind="measurement"):
            weight = record.payload.get("weight_kg")
            if valid_number(weight, 700):
                points[parse_date(record.external_id)] = weight
    points.update((day, float(kg)) for day, kg in Bodyweight.objects.filter(user=user).values_list("day", "kg"))
    return sorted(points.items())


def training(user, days, exercise="", muscle="", *, today=None, search=""):
    today = today or timezone.localdate()
    current_start = today - timedelta(days=days - 1)
    previous_start = current_start - timedelta(days=days)
    records = HevyRecord.objects.filter(user=user)
    templates = {row.external_id: row.payload for row in records.filter(kind="template")}
    workouts = records.filter(kind="workout").order_by("occurred", "pk")
    frequency = [0, 0]
    active_days = set()
    weekly = Counter()
    workout_summary = []
    volume = [0, 0]
    volume_days = Counter()
    muscles = Counter()
    groups = set()
    names = {}
    best = {}
    records_set = []
    sessions = defaultdict(dict)
    for workout in workouts:
        day = timezone.localtime(workout.occurred).date()
        if day > today:
            continue
        period = 0 if day >= current_start else 1 if day >= previous_start else None
        matched = False
        for item in workout.payload.get("exercises") or []:
            identity = item.get("exercise_template_id")
            if not identity:
                continue
            title = item.get("title") or "Unnamed exercise"
            names[identity] = title
            template = templates.get(identity, {})
            group = template.get("primary_muscle_group")
            group = group if isinstance(group, str) and group else "unknown"
            groups.add(group)
            if (exercise and exercise != identity) or (muscle and muscle != group):
                continue
            if search and search.casefold() not in title.casefold():
                continue
            matched = True
            exercise_type = template.get("type")
            for row in item.get("sets") or []:
                if row.get("type") not in {"normal", "failure", "dropset"}:
                    continue
                reps, kg = row.get("reps"), row.get("weight_kg")
                complete_reps = valid_number(reps, 10000) and reps == int(reps)
                if period == 0 and complete_reps:
                    muscles[group] += 1
                # Only external-load strength sets have comparable kg semantics.
                if exercise_type != "weight_reps" or not complete_reps or not valid_number(kg, 2000):
                    continue
                if period is not None:
                    volume[period] += kg * reps
                if period == 0:
                    volume_days[day] += kg * reps
                if kg > best.get(identity, 0):
                    best[identity] = kg
                    if period == 0:
                        records_set.append((day, title, kg, reps))
                if period is not None and reps <= 10:
                    estimate = kg if reps == 1 else kg * (1 + reps / 30)
                    points = sessions[identity]
                    points[day] = max(points.get(day, 0), estimate)
        if period is not None and (matched or not (exercise or muscle or search)):
            frequency[period] += 1
            if period == 0:
                active_days.add(day)
                weekly[day - timedelta(days=day.weekday())] += 1
                workout_summary.append((day, workout_minutes(workout)))
    progression = []
    for identity, points in sessions.items():
        current = [(day, round(value, 1)) for day, value in points.items() if day >= current_start]
        previous = [value for day, value in points.items() if day < current_start]
        if not current:
            continue
        peak = max(value for _, value in current)
        prior = round(max(previous), 1) if previous else None
        progression.append({
            "title": names[identity], "points": current, "peak": peak, "prior": prior,
            "plateau": len(current) >= 4 and len(previous) >= 2 and prior is not None
            and abs(peak - prior) / prior <= 0.02,
        })
    week_start = current_start - timedelta(days=current_start.weekday())
    weeks = [week_start + timedelta(days=n) for n in range(0, (today - week_start).days + 1, 7)]
    return {
        "frequency": frequency, "active_days": len(active_days),
        "weekly": [(week, weekly[week]) for week in weeks],
        "volume": [round(value, 1) for value in volume],
        "volume_days": sorted((day, round(value, 1)) for day, value in volume_days.items()),
        "muscles": muscles.most_common(), "records": list(reversed(records_set)),
        "progression": progression, "workout_summary": workout_summary,
        "exercises": sorted(names.items(), key=lambda item: item[1].casefold()),
        "groups": sorted(groups),
    }
