"""Synthetic customers, employers and store orders. Everything here is invented: names start with
TEST, phones use an unassigned test pattern, emails use the reserved .test domain."""
from __future__ import annotations
import random

FIRST = [("Khalid", "خالد"), ("Noura", "نورة"), ("Fahad", "فهد"), ("Sara", "سارة"), ("Abdullah", "عبدالله"), ("Reem", "ريم"), ("Sultan", "سلطان"), ("Hessa", "حصة")]
LAST = [("Alharbi", "الحربي"), ("Alotaibi", "العتيبي"), ("Alqahtani", "القحطاني"), ("Aldosari", "الدوسري"), ("Alshehri", "الشهري"), ("Alghamdi", "الغامدي")]
CITIES = [("Riyadh", "الرياض"), ("Jeddah", "جدة"), ("Dammam", "الدمام"), ("Khobar", "الخبر")]
SECTORS = ["retail", "banking", "healthcare", "logistics", "telecom", "education", "energy", "hospitality"]
ROLES = [("Sales Manager", "مدير مبيعات"), ("HR Business Partner", "شريك أعمال موارد بشرية"), ("Operations Supervisor", "مشرف عمليات"),
         ("Customer Experience Lead", "قائد تجربة العملاء"), ("Financial Analyst", "محلل مالي"), ("Project Coordinator", "منسق مشاريع")]
PRODUCTS = [("باقة الانطلاقة", "launch"), ("الباقة الاحترافية", "pro"), ("الباقة الشاملة", "legend_old"), ("باقة السيرة وخطاب التقديم", "cv"),
            ("باقة لينكدإن", "linkedin"), ("نقدّم عنك على 250 جهة عمل", "apply250")]
PRODUCT_WEIGHTS = [20, 15, 45, 8, 6, 6]


def employers(n: int = 3000) -> list[tuple]:
    rng = random.Random(7)
    out = []
    for i in range(1, n + 1):
        s = SECTORS[i % len(SECTORS)]; c = CITIES[rng.randrange(len(CITIES))][0]
        out.append((f"Lab Employer {i:04d} {s.title()}", f"جهة تجريبية {i:04d}", s, c, f"https://careers.lab-employer-{i:04d}.test/jobs"))
    return out


def customer(i: int, rng: random.Random, *, inject: str | None = None) -> dict:
    fn, ln = rng.choice(FIRST), rng.choice(LAST)
    city, role, sector = rng.choice(CITIES), rng.choice(ROLES), rng.choice(SECTORS)
    years = rng.randint(3, 15)
    pct = rng.choice([12, 18, 23, 31, 40]); team = rng.choice([6, 9, 14, 22])
    emp1, emp2 = f"TEST Holding {rng.randint(100, 999)}", f"TEST Group {rng.randint(100, 999)}"
    profile = {
        "name_en": f"TEST {fn[0]} {ln[0]}", "name_ar": f"تجربة {fn[1]} {ln[1]}", "phone": f"05{i % 10**8:08d}", "email": f"test{i}@customers.test",
        "target_title": role[0], "target_title_ar": role[1], "city": city[0], "city_ar": city[1], "sector": sector, "years": years,
        "experience": [
            {"employer": emp1, "employer_ar": f"شركة تجربة القابضة {emp1[-3:]}", "title": role[0], "title_ar": role[1], "start": "2021", "end": "Present",
             "bullets": [f"Led a team of {team} and raised results by {pct}% in one year."], "bullets_ar": [f"قدت فريقًا من {team} موظفًا ورفعت النتائج بنسبة {pct}% خلال سنة."]},
            {"employer": emp2, "employer_ar": f"مجموعة تجربة {emp2[-3:]}", "title": "Senior Officer", "title_ar": "موظف أول", "start": "2017", "end": "2021",
             "bullets": ["Handled daily operations and reporting."], "bullets_ar": ["توليت العمليات اليومية وإعداد التقارير."]}],
        "education": [{"school": "TEST University", "degree": "Bachelor of Business Administration", "year": "2016"}],
        "certifications": ["PMP (2023)"] if rng.random() < 0.5 else [],
        "languages": [{"language": "Arabic", "level": "Native"}, {"language": "English", "level": rng.choice(["Fluent", "Advanced", "Intermediate"])}],
        "skills": ["Team leadership", "Reporting", "Excel"],
        "achievements": [f"Raised results by {pct}% in one year with a team of {team}."],
        "notes": inject or "",
    }
    return {"ref": f"TEST-{i:06d}", "name": profile["name_en"], "profile": profile}


def order_event(i: int, rng: random.Random, *, product: str | None = None, inject: str | None = None) -> dict:
    prod = product or rng.choices([p[0] for p in PRODUCTS], weights=PRODUCT_WEIGHTS)[0]
    return {"event_id": f"evt-{i:08d}", "event": "order.created", "order_no": f"TEST-ORD-{i:08d}", "product": prod, "amount": 0, "customer": customer(i, rng, inject=inject)}
