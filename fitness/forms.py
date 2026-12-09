from decimal import Decimal

from django import forms
from django.core.validators import RegexValidator
from django.utils import timezone

from .models import FoodEntry, Preferences

decimal = forms.DecimalField


class GoalsForm(forms.ModelForm):
    calories = forms.IntegerField(min_value=1, max_value=20000, required=False)
    protein = forms.IntegerField(min_value=1, max_value=2000, required=False)
    carbs = forms.IntegerField(min_value=1, max_value=3000, required=False)
    fat = forms.IntegerField(min_value=1, max_value=2000, required=False)
    target_weight = decimal(label="Target bodyweight (kg)", min_value=1, max_value=700,
                            decimal_places=2, required=False)

    class Meta:
        model = Preferences
        fields = ["goal", "calories", "protein", "carbs", "fat", "target_weight"]


class HevyForm(forms.Form):
    key = forms.CharField(label="Personal API key", max_length=200,
                          widget=forms.PasswordInput(attrs={"autocomplete": "off"}))


class FoodForm(forms.ModelForm):
    grams = decimal(label="Quantity (g)", min_value=Decimal("0.01"), max_value=10000,
                    decimal_places=2, required=False)
    serving = decimal(label="Serving size (g)", min_value=Decimal("0.01"), max_value=10000,
                      decimal_places=2, required=False)
    servings = decimal(label="Number of servings", min_value=Decimal("0.01"), max_value=100,
                       decimal_places=2, required=False)
    kcal = decimal(label="Calories per 100 g (kcal)", min_value=0, max_value=1000,
                   decimal_places=2, required=False)
    protein = decimal(label="Protein per 100 g (g)", min_value=0, max_value=100,
                       decimal_places=2, required=False)
    carbs = decimal(label="Carbohydrates per 100 g (g)", min_value=0, max_value=100,
                     decimal_places=2, required=False)
    fat = decimal(label="Fat per 100 g (g)", min_value=0, max_value=100,
                   decimal_places=2, required=False)
    barcode = forms.CharField(required=False, widget=forms.HiddenInput, validators=[
        RegexValidator(r"^[0-9]{8,14}\Z", "Enter an 8 to 14 digit barcode.")
    ])

    class Meta:
        model = FoodEntry
        fields = ["meal", "name", "grams", "serving", "servings", "kcal",
                  "protein", "carbs", "fat", "barcode", "favorite"]

    def clean(self):
        values = super().clean()
        grams, serving, servings = (values.get(field) for field in ("grams", "serving", "servings"))
        if serving is not None or servings is not None:
            if grams is not None:
                self.add_error("grams", "Use grams or servings for this entry.")
            if serving is None or servings is None:
                self.add_error("servings", "Enter both a serving size and a number of servings.")
            elif grams is None:
                try:
                    values["grams"] = self.fields["grams"].clean(round(serving * servings, 2))
                except forms.ValidationError as error:
                    self.add_error("servings", error)
        elif grams is None and "grams" not in self.errors:
            self.add_error("grams", "Enter a quantity or use the serving fields.")
        return values


class CopyMealForm(forms.Form):
    source = forms.DateField(label="Copy from date", widget=forms.DateInput(attrs={"type": "date"}))
    meal = forms.ChoiceField(choices=FoodEntry.Meal.choices)


class WeightForm(forms.Form):
    day = forms.DateField(label="Date", widget=forms.DateInput(attrs={"type": "date"}))
    kg = decimal(label="Bodyweight (kg)", min_value=1, max_value=700, decimal_places=2)

    def clean_day(self):
        day = self.cleaned_data["day"]
        if day > timezone.localdate():
            raise forms.ValidationError("Use today or an earlier date.")
        return day


class CoachSettingsForm(forms.Form):
    key = forms.CharField(label="OpenRouter API key", required=False, max_length=200,
                          widget=forms.PasswordInput(attrs={"autocomplete": "off"}))
    model = forms.CharField(max_length=120, validators=[
        RegexValidator(r"^[\w.-]+/[\w.:-]+\Z", "Use a model ID in provider/model format.")
    ])
    daily_limit = forms.IntegerField(label="Requests per day", min_value=1, max_value=30)
    consent = forms.BooleanField(required=False, label="Send my chat and selected summaries to OpenRouter")


class ConversationForm(forms.Form):
    title = forms.CharField(max_length=100)


class PromptForm(forms.Form):
    prompt = forms.CharField(label="Message", max_length=1500, widget=forms.Textarea(attrs={"rows": 3}))
    context = forms.ChoiceField(label="Local data to include", choices=[
        ("none", "Chat only"), ("nutrition", "Nutrition and bodyweight"),
        ("training", "Training summary"), ("all", "Training, nutrition and bodyweight"),
    ])
    period = forms.TypedChoiceField(choices=[(7, "7 days"), (30, "30 days"), (90, "90 days")], coerce=int)
    exercise = forms.CharField(label="Exercise name contains", max_length=80, required=False)
