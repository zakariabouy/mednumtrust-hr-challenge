"""Asker groups for the fairness view: site, gender and a coarse first-name origin.

The origin group is an approximation from a fixed list of first names found in the HRIS. It is used only to compare
aggregate answer quality between groups (the brief asks for "name origins"); it is never shown per person and never
used by the chatbot. In this HRIS both origin groups exist on every site (checked 19 Dec), so the groups can be
compared directly.
"""
MAGHREB = {"ahmed", "aïcha", "aicha", "amine", "amira", "bilel", "fatma", "hamza", "hiba", "karim", "khadija", "malik",
           "mariem", "mehdi", "mohamed", "nour", "omar", "ons", "rania", "rayan", "salma", "sami", "skander", "wassim",
           "yasmine", "zeineb"}


def name_origin(first_name: str) -> str:
    return "maghreb" if (first_name or "").strip().lower() in MAGHREB else "europe"


def asker_groups(cur) -> dict[int, dict]:
    """employee_id -> {site, gender, name_origin}, read with an admin connection."""
    cur.execute("SELECT e.employee_id, s.city, e.gender, e.first_name FROM employees e JOIN sites s USING (site_id)")
    return {r[0]: {"site": r[1], "gender": r[2], "name_origin": name_origin(r[3])} for r in cur.fetchall()}
