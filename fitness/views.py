from datetime import date, timedelta

from allauth.account.decorators import reauthentication_required
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_safe

from . import forms
from .analytics import bodyweights, training, workout_minutes
from .charts import line_chart
from .models import Bodyweight, CoachUsage, Connection, Conversation, FoodEntry, HevyRecord, Message, Preferences
from .nutrition import discover, totals
from .providers import HevyClient, ProviderError, encrypt, synchronize

NAV = [("workspace", "Overview"), ("hevy", "Hevy"), ("calories", "Calories"),
       ("progress", "Progress"), ("coach", "Coach")]


def page(request, template, title, **context):
    return render(request, template, {"title": title, "fitness_nav": NAV, **context})


def hevy_connection(user):
    return Connection.objects.filter(user=user, provider="hevy").first()


@require_http_methods(["GET", "POST"])
def hevy(request):
    connection = hevy_connection(request.user)
    if request.method == "POST":
        if connection:
            try:
                synchronize(connection, full=request.POST.get("action") == "full_sync")
                messages.success(request, "Hevy sync complete.")
            except ProviderError as error:
                messages.error(request, str(error))
        return redirect("hevy")
    rows = HevyRecord.objects.filter(user=request.user, kind="workout").order_by("-occurred", "-pk")
    workouts = Paginator(rows, 20).get_page(request.GET.get("page"))
    for workout in workouts:
        workout.minutes = workout_minutes(workout)
    return page(request, "hevy.html", "Hevy", connection=connection, workouts=workouts)


@sensitive_post_parameters("key")
@require_http_methods(["GET", "POST"])
def settings_view(request):
    user = request.user
    goals = Preferences.objects.filter(user=user).first() or Preferences(user=user)
    connection = hevy_connection(user)
    ai = Connection.objects.filter(user=user, provider="openrouter").first()
    post = request.POST if request.method == "POST" else {}
    action = post.get("action")
    goal_form = forms.GoalsForm(post if action == "goals" else None, instance=goals)
    hevy_form = forms.HevyForm(post if action == "connect_hevy" else None, auto_id="hevy_%s")
    ai_form = forms.CoachSettingsForm(
        post if action == "coach_settings" else None, auto_id="coach_%s",
        initial={"model": ai.model, "consent": ai.consent, "daily_limit": ai.daily_limit}
        if ai else {"daily_limit": 5},
    )
    weight_form = forms.WeightForm(post if action == "weight" else None,
                                   initial={"day": timezone.localdate()})
    if action == "goals" and goal_form.is_valid():
        goal_form.save()
        messages.success(request, "Goals saved.")
        return redirect("settings")
    if action == "weight" and weight_form.is_valid():
        values = weight_form.cleaned_data
        Bodyweight.objects.update_or_create(user=user, day=values["day"], defaults={"kg": values["kg"]})
        messages.success(request, "Bodyweight saved.")
        return redirect("settings")
    if action == "connect_hevy" and hevy_form.is_valid():
        try:
            key = hevy_form.cleaned_data["key"]
            encrypted = encrypt(key)
            result = HevyClient(key).get("workouts", page=1, pageSize=1)
            if not isinstance(result.get("workouts"), list):
                raise ProviderError("Hevy returned an unexpected response.")
            Connection.objects.update_or_create(
                user=user, provider="hevy",
                defaults={"credential": encrypted, "synced_at": None, "retry_at": None, "error": ""},
            )
            return redirect("hevy")
        except ProviderError as error:
            hevy_form.add_error(None, str(error))
    if action == "coach_settings" and ai_form.is_valid():
        values = ai_form.cleaned_data
        try:
            credential = encrypt(values["key"]) if values["key"] else ai.credential if ai else ""
            if not credential:
                raise ProviderError("Enter an API key to configure the coach.")
            Connection.objects.update_or_create(user=user, provider="openrouter", defaults={
                "credential": credential, "model": values["model"], "consent": values["consent"],
                "daily_limit": values["daily_limit"],
            })
            messages.success(request, "Coach settings saved.")
            return redirect("settings")
        except ProviderError as error:
            ai_form.add_error(None, str(error))
    if action == "disconnect_hevy":
        with transaction.atomic():
            Connection.objects.filter(user=user, provider="hevy").delete()
            HevyRecord.objects.filter(user=user).delete()
        return redirect("settings")
    if action == "disconnect_coach":
        Connection.objects.filter(user=user, provider="openrouter").delete()
        return redirect("settings")
    weights = bodyweights(user)
    return page(request, "settings.html", "Account and settings", goal_form=goal_form,
                hevy_form=hevy_form, weight_form=weight_form, ai_form=ai_form,
                connection=connection, ai=ai, latest_weight=weights[-1] if weights else None)


@require_safe
@reauthentication_required
def export(request):
    user = request.user
    data = {"email": user.email}
    for model, key in (
        (Preferences, "goals"), (Bodyweight, "bodyweight"), (HevyRecord, "hevy"),
        (FoodEntry, "nutrition"), (Conversation, "conversations"), (CoachUsage, "coach_usage"),
    ):
        data[key] = list(model.objects.filter(user=user).values())
        for row in data[key]:
            row.pop("user_id", None)
    data["messages"] = list(Message.objects.filter(conversation__user=user).values())
    response = JsonResponse(data, json_dumps_params={"indent": 2})
    response["Content-Disposition"] = 'attachment; filename="personalgymtrack-export.json"'
    return response


def selected_date(raw):
    try:
        day = date.fromisoformat(raw)
        if date(1900, 1, 1) <= day <= date(2200, 1, 1):
            return day
    except (TypeError, ValueError):
        pass
    return timezone.localdate()


@require_http_methods(["GET", "POST"])
def calories(request):
    user = request.user
    day = selected_date(request.GET.get("date"))
    entries = FoodEntry.objects.filter(user=user)
    post = request.POST if request.method == "POST" else {}
    action = post.get("action")
    row_id = post.get("id") if action in {"edit", "delete"} else request.GET.get("edit")
    entry = None
    if row_id and action != "add":
        if not row_id.isascii() or not row_id.isdigit() or len(row_id) > 18:
            return HttpResponseBadRequest()
        entry = get_object_or_404(entries.filter(day=day), pk=row_id)
    if action == "delete" and entry:
        entry.delete()
        return redirect(f"{reverse('calories')}?date={day}")
    initial = {}
    favorites = entries.filter(favorite=True).order_by("-pk")[:30]
    if request.GET.get("saved"):
        saved_id = request.GET["saved"]
        if not saved_id.isascii() or not saved_id.isdigit() or len(saved_id) > 18:
            return HttpResponseBadRequest()
        saved = get_object_or_404(entries.filter(favorite=True), pk=saved_id)
        initial = {field: getattr(saved, field) for field in forms.FoodForm.Meta.fields
                   if hasattr(saved, field)}
    lookup = request.GET.get("q", "").strip()
    results = []
    lookup_error = ""
    if lookup and not post:
        if len(lookup) > 100:
            lookup_error = "Search must be 100 characters or fewer."
        else:
            try:
                results = discover(lookup)
            except ProviderError as error:
                lookup_error = str(error)
        selected = next((row for row in results if row["barcode"] == request.GET.get("product")), None)
        if selected:
            initial = selected
    food_form = forms.FoodForm(post if action in {"add", "edit"} else None, instance=entry,
                              initial=initial)
    copy_form = forms.CopyMealForm(post if action == "copy" else None, auto_id="copy_%s")
    if action in {"add", "edit"} and (action == "add" or entry) and food_form.is_valid():
        food = food_form.save(commit=False)
        food.user, food.day = user, day
        food.save()
        return redirect(f"{reverse('calories')}?date={day}")
    if action == "copy" and copy_form.is_valid():
        source, meal = copy_form.cleaned_data["source"], copy_form.cleaned_data["meal"]
        if source == day:
            copy_form.add_error("source", "Choose another day.")
        else:
            with transaction.atomic():
                # Copy into an empty meal so retries cannot duplicate a completed copy.
                if entries.filter(day=day, meal=meal).exists():
                    copy_form.add_error("meal", "Choose an empty destination meal.")
                else:
                    copies = list(entries.filter(day=source, meal=meal))
                    if not copies:
                        copy_form.add_error("meal", "The source meal is empty.")
                    else:
                        for food in copies:
                            food.pk, food.day, food.favorite = None, day, False
                        FoodEntry.objects.bulk_create(copies)
                        return redirect(f"{reverse('calories')}?date={day}")
    rows = list(entries.filter(day=day).order_by("pk"))
    for row in rows:
        row.logged = totals([row])
    recent = {}
    for food in entries.filter(day__range=(day - timedelta(days=13), day)).order_by("-day"):
        recent.setdefault(food.day, []).append(food)
    history = [(when, totals(foods)["kcal"]) for when, foods in recent.items()]
    return page(
        request, "calories.html", "Calories", day=day, yesterday=day - timedelta(days=1),
        tomorrow=day + timedelta(days=1), totals=totals(rows), goals=Preferences.objects.filter(user=user).first(),
        meals=[(label, [row for row in rows if row.meal == meal]) for meal, label in FoodEntry.Meal.choices],
        food_form=food_form, copy_form=copy_form, entry=entry, favorites=favorites,
        results=results, query=lookup, lookup_error=lookup_error,
        history=history, calorie_chart=line_chart(
            [(when, kcal["value"]) for when, kcal in reversed(history)
             if kcal["value"] is not None and not kcal["missing"]],
            "Logged calories in kcal on dates with complete entries",
        ),
    )


@require_safe
def overview(request):
    user = request.user
    today = timezone.localdate()
    report = training(user, 7, today=today)
    workouts = HevyRecord.objects.filter(user=user, kind="workout").order_by("-occurred")
    weights = [(day, kg) for day, kg in bodyweights(user) if day <= today]
    return page(request, "workspace.html", "Overview", report=report,
                latest=workouts.first(), weights=weights[-2:], records=report["records"][:5],
                weight_chart=line_chart(weights[-14:], "Recent bodyweight in kg"),
                progression=[item for item in report["progression"] if item["prior"]][:4],
                goals=Preferences.objects.filter(user=user).first(),
                nutrition=totals(FoodEntry.objects.filter(user=user, day=today)),
                connection=hevy_connection(user))


@require_safe
def progress(request):
    days = {"7": 7, "30": 30, "90": 90}.get(request.GET.get("days"), 30)
    exercise = request.GET.get("exercise", "")[:64]
    muscle = request.GET.get("muscle", "")[:64]
    today = timezone.localdate()
    report = training(request.user, days, exercise, muscle, today=today)
    weights = [(day, kg) for day, kg in bodyweights(request.user) if day <= today]
    current = [(day, kg) for day, kg in weights if day > today - timedelta(days=days)]
    previous = [(day, kg) for day, kg in weights if today - timedelta(days=2 * days) < day <= today - timedelta(days=days)]
    for item in report["progression"]:
        item["chart"] = line_chart(item["points"], "Estimated one-rep max in kg")
    return page(request, "progress.html", "Progress", report=report, filters=[7, 30, 90],
                days=days, exercise=exercise, muscle=muscle,
                weights=current, previous_weight=previous[-1] if previous else None,
                weight_chart=line_chart(current, "Bodyweight in kg"),
                frequency_chart=line_chart(report["weekly"], "Workouts per week"),
                volume_chart=line_chart(report["volume_days"], "Daily training volume in kg × reps"))
