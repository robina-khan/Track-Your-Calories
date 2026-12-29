"""Pakistani meal calorie tracker (Streamlit + Groq)."""
import json
import uuid
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import streamlit as st
from groq import Groq

st.set_page_config(page_title="Calorie Tracker", page_icon="🍲")
st.markdown("<style>.stButton button,.stDownloadButton button"
            "{min-height:3.2rem;width:100%;font-size:1.1rem}</style>",
            unsafe_allow_html=True)

MEALS = ["Breakfast", "Lunch", "Dinner", "Snacks"]
ACTIVITY = {"Sedentary (little exercise)": 1.2, "Light (1-3 days/week)": 1.375,
            "Moderate (3-5 days/week)": 1.55, "Very active (6-7 days/week)": 1.725,
            "Extra active (physical job + training)": 1.9}
GOALS = {"Maintain": 0, "Gradual loss": -500, "Gradual gain": 300}
MINIMUM = {"Female": 1200, "Male": 1500}

# name, portion, grams, kcal, protein, carbs, fat (approximate, per portion)
FOOD_CSV = """Roti (chapati),1 medium,45,120,4,24,1
Tandoori roti,1 piece,90,240,8,49,1
Naan,1 piece,100,290,9,50,6
Paratha,1 medium,80,260,5,33,12
Aloo paratha,1 piece,130,320,7,45,13
Puri,1 piece,30,110,2,13,6
Double roti (bread),1 slice,30,80,3,15,1
Boiled rice,1 cup,160,205,4,45,0.4
Chicken biryani,1 plate,350,550,28,65,19
Beef biryani,1 plate,350,610,28,64,26
Chicken pulao,1 plate,300,450,22,58,14
Daal chana,1 cup,240,270,14,38,7
Daal masoor,1 cup,240,220,13,32,5
Daal mash,1 cup,220,300,16,34,11
Chana chaat,1 cup,200,270,12,42,6
Lobia,1 cup,220,250,13,38,6
Kidney beans curry,1 cup,220,260,13,37,7
Chicken salan,1 cup,240,300,28,7,18
Chicken karahi,1 cup,220,380,32,7,25
Beef salan,1 cup,240,380,30,7,26
Mutton salan,1 cup,240,400,29,6,29
Nihari,1 bowl,300,500,35,12,35
Haleem,1 bowl,300,420,28,40,17
Keema,1 cup,200,400,30,8,28
Seekh kebab,1 piece,60,150,11,2,11
Shami kebab,1 piece,60,140,9,8,8
Chapli kebab,1 piece,120,360,21,8,27
Chicken tikka,1 leg piece,150,270,35,3,13
Fried fish,1 piece,120,280,23,10,16
Boiled egg,1 egg,50,75,6,0.6,5
Fried egg / omelette,1 egg,60,120,6,1,10
Aloo sabzi,1 cup,200,230,4,32,10
Bhindi,1 cup,180,180,4,15,12
Palak / saag,1 cup,200,200,7,14,13
Mixed vegetables,1 cup,200,170,5,20,8
Dahi (yogurt),1 cup,245,150,8,11,8
Raita,half cup,120,75,4,6,4
Lassi (sweet),1 glass,250,220,8,32,7
Milk (full fat),1 glass,250,155,8,12,8
Chai (milk and sugar),1 cup,200,110,3,15,4
Green tea (no sugar),1 cup,200,2,0,0,0
Samosa,1 piece,100,310,6,32,18
Pakora,4 pieces,80,250,6,22,15
Rusk,2 pieces,30,125,3,21,3
Jalebi,2 pieces,60,230,1,40,8
Gulab jamun,1 piece,50,160,2,24,6
Kheer,1 cup,220,320,8,48,11
Halwa (sooji),half cup,120,380,4,52,18
Banana,1 medium,120,105,1,27,0.4
Apple,1 medium,180,95,0.5,25,0.3
Mango,1 cup,165,100,1,25,0.6
Dates (khajoor),3 pieces,24,70,0.6,18,0.1
Almonds,10 pieces,12,70,2.5,2.5,6"""


def build_foods():
    foods = {}
    for line in FOOD_CSV.splitlines():
        name, portion, *nums = line.split(",")
        grams, *nutrients = map(float, nums)
        foods[name] = {"portion": portion, "grams": grams, "n": nutrients}
    return foods


# Data is saved in the visitor's own browser, so users never share records.
LOADER = st.components.v2.component("loader", js="""
export default function({ setStateValue }) {
  let saved = "";
  try { saved = localStorage.getItem("calorie_v1") || ""; } catch (e) {}
  setStateValue("loaded", saved);
}""")
SAVER = st.components.v2.component("saver", js="""
export default function({ data }) {
  try { localStorage.setItem("calorie_v1", data); } catch (e) {}
}""")

if "db" not in st.session_state:
    result = LOADER(key="loader", on_loaded_change=lambda: None)
    if result.loaded is None:
        st.info("Loading your data...")
        st.stop()
    empty = {"profile": {}, "log": [], "custom": {}}
    try:
        st.session_state.db = {**empty, **json.loads(result.loaded or "{}")}
    except ValueError:
        st.session_state.db = empty

db = st.session_state.db
foods = {**build_foods(), **db["custom"]}
today = datetime.now(timezone(timedelta(hours=5))).date()  # Pakistan time


def restriction(p):
    if p and (p["age"] < 18 or p["special"]):
        return ("We don't set calorie targets for people under 18, or during "
                "pregnancy or breastfeeding. Please speak with a registered "
                "dietitian or doctor.")
    return None


def target(p):
    """Return (daily kcal, calculation text) using Mifflin-St Jeor."""
    s = 5 if p["sex"] == "Male" else -161
    bmr = 10 * p["kg"] + 6.25 * p["cm"] - 5 * p["age"] + s
    factor = ACTIVITY[p["activity"]]
    tdee = bmr * factor
    change = GOALS[p["goal"]]
    bmi = p["kg"] / (p["cm"] / 100) ** 2
    note = ""
    if change < 0 and bmi < 18.5:
        change = 0
        note = ("\nA loss target isn't suitable at this height and weight, so "
                "maintenance is shown. A dietitian can guide you.")
    kcal = max(round(tdee + change), MINIMUM[p["sex"]])
    text = (f"BMR = 10×{p['kg']:.1f} + 6.25×{p['cm']:.1f} − 5×{p['age']} "
            f"{'+ 5' if s > 0 else '− 161'} = {bmr:.0f} kcal\n"
            f"Daily use = {bmr:.0f} × {factor} = {tdee:.0f} kcal\n"
            f"Goal adjustment = {change:+d} kcal\n"
            f"Target (never below {MINIMUM[p['sex']]}) = {kcal} kcal{note}")
    return kcal, text


def totals(day):
    sums = [0.0, 0.0, 0.0, 0.0]
    for e in db["log"]:
        if e["date"] == day:
            sums = [a + b * e["grams"] for a, b in zip(sums, e["per_g"])]
    return sums


profile = db["profile"]
blocked = restriction(profile)
st.title("🍲 Calorie Tracker")
dash, log_tab, custom_tab, profile_tab = st.tabs(
    ["Dashboard", "Food log", "My foods", "Profile"])

with profile_tab:
    age = st.number_input("Age", 10, 100, profile.get("age", 25))
    sex = st.radio("Sex", ["Female", "Male"], horizontal=True,
                   index=["Female", "Male"].index(profile.get("sex", "Female")))
    special = sex == "Female" and st.checkbox(
        "Pregnant or breastfeeding", profile.get("special", False))
    cm, kg = profile.get("cm", 165.0), profile.get("kg", 65.0)
    if st.radio("Height unit", ["cm", "ft/in"], horizontal=True) == "cm":
        cm = st.number_input("Height (cm)", 100.0, 230.0, float(cm))
    else:
        feet, inches = divmod(round(cm / 2.54), 12)
        a, b = st.columns(2)
        feet = a.number_input("Feet", 3, 7, min(max(feet, 3), 7))
        inches = b.number_input("Inches", 0, 11, inches)
        cm = (feet * 12 + inches) * 2.54
    if st.radio("Weight unit", ["kg", "lbs"], horizontal=True) == "kg":
        kg = st.number_input("Weight (kg)", 30.0, 250.0, float(kg))
    else:
        kg = st.number_input("Weight (lbs)", 66.0, 551.0,
                             round(kg * 2.20462, 1)) / 2.20462
    names = list(ACTIVITY)
    activity = st.selectbox("Activity level", names, index=names.index(
        profile.get("activity", names[0])))
    goal = st.selectbox("Goal", list(GOALS), index=list(GOALS).index(
        profile.get("goal", "Maintain")))
    if st.button("Save profile", type="primary"):
        db["profile"] = dict(age=age, sex=sex, special=special, cm=cm, kg=kg,
                             activity=activity, goal=goal)
        st.rerun()
    if blocked:
        st.info(blocked)
    elif profile:
        st.subheader("How your target is calculated")
        st.code(target(profile)[1], language=None)
        st.caption("An estimate, not medical advice.")
    st.download_button("Download my data", json.dumps(db),
                       "calorie_backup.json")

with log_tab:
    day = st.date_input("Date", today, max_value=today).isoformat()
    meal = st.selectbox("Meal", MEALS)
    food = st.selectbox("Food", list(foods))
    info = foods[food]
    qty = st.number_input(
        f"Portions (1 = {info['portion']}, {info['grams']:.0f} g)",
        0.25, 20.0, 1.0, 0.25)
    k, p, c, f = (x * qty for x in info["n"])
    st.caption(f"{k:.0f} kcal · protein {p:.1f} g · carbs {c:.1f} g · fat {f:.1f} g")
    if st.button("Add food", type="primary"):
        db["log"].append({
            "id": uuid.uuid4().hex, "date": day, "meal": meal, "food": food,
            "grams": info["grams"] * qty,
            "per_g": [x / info["grams"] for x in info["n"]]})
        st.rerun()
    for m in MEALS:
        st.subheader(m)
        for e in [e for e in db["log"] if e["date"] == day and e["meal"] == m]:
            label = f"{e['food']}: {e['grams']:.0f} g, {e['per_g'][0] * e['grams']:.0f} kcal"
            with st.expander(label):
                grams = st.number_input("Grams", 1.0, 5000.0, float(e["grams"]),
                                        key="g" + e["id"])
                new_meal = st.selectbox("Meal", MEALS, MEALS.index(m),
                                        key="m" + e["id"])
                a, b = st.columns(2)
                if a.button("Save changes", key="s" + e["id"]):
                    e.update(grams=grams, meal=new_meal)
                    st.rerun()
                if b.button("Delete", key="d" + e["id"]):
                    db["log"].remove(e)
                    st.rerun()

with custom_tab:
    st.write("Add a food using the values for one portion.")
    name = st.text_input("Food name").strip()
    portion = st.text_input("Portion", "1 serving")
    grams = st.number_input("Grams per portion", 1.0, 2000.0, 100.0)
    values = [st.number_input(x, 0.0, 3000.0, 0.0) for x in
              ["Calories (kcal)", "Protein (g)", "Carbs (g)", "Fat (g)"]]
    if st.button("Save food"):
        if name:
            db["custom"][name] = {"portion": portion, "grams": grams, "n": values}
            st.rerun()
        st.warning("Please enter a food name.")
    for saved in list(db["custom"]):
        if st.button(f"Remove {saved}", key="rm" + saved):
            del db["custom"][saved]
            st.rerun()

with dash:
    eaten, *macros = totals(today.isoformat())
    goal_kcal = None
    if not profile:
        st.info("Save your profile to see a daily target.")
    elif blocked:
        st.info(blocked)
    else:
        goal_kcal = target(profile)[0]
    cols = st.columns(3)
    cols[0].metric("Eaten today", f"{eaten:.0f} kcal")
    if goal_kcal:
        cols[1].metric("Target", f"{goal_kcal} kcal")
        left = goal_kcal - eaten
        cols[2].metric("Remaining" if left >= 0 else "Above target",
                       f"{abs(left):.0f} kcal")
        st.progress(min(eaten / goal_kcal, 1.0))
    # Macro split: 20% protein, 50% carbs, 30% fat
    for col, label, got, share, per in zip(
            st.columns(3), ["Protein", "Carbs", "Fat"], macros,
            [0.2, 0.5, 0.3], [4, 4, 9]):
        goal_g = f" / {goal_kcal * share / per:.0f}" if goal_kcal else ""
        col.metric(label, f"{got:.0f}{goal_g} g")

    st.subheader("Last 7 days (kcal)")
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    st.bar_chart(pd.DataFrame(
        {"kcal": [totals(d.isoformat())[0] for d in days]},
        index=[d.strftime("%m-%d") for d in days]))

    if goal_kcal and st.button("Suggest a Pakistani meal"):
        try:
            client = Groq(api_key=st.secrets["GROQ_API_KEY"])
            reply = client.chat.completions.create(
                model=st.secrets.get("GROQ_MODEL", "openai/gpt-oss-20b"),
                reasoning_effort="low",
                max_completion_tokens=1000,
                messages=[
                    {"role": "system", "content":
                     "You suggest balanced Pakistani meals for adults. Be kind "
                     "and brief. Never shame, and never advise skipping meals, "
                     "fasting, purging or exercising to make up for food."},
                    {"role": "user", "content":
                     f"Daily target {goal_kcal} kcal, eaten {eaten:.0f} kcal "
                     "so far. Suggest one filling meal or snack with portions."}])
            st.write(reply.choices[0].message.content)
            st.caption("AI suggestion. Check portions and any allergies yourself.")
        except Exception as error:
            st.error("Suggestions aren't available right now. Check your Groq "
                     f"key and model. ({type(error).__name__})")

# Save after every run
SAVER(key="saver", data=json.dumps(db))
