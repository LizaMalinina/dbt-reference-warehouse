"""The two helpers of the extract script that decide the Type 2 history of a company."""
import datetime as dt

from fetch_data import parse_date, split_location, status_as_of

HISTORY = [
    {"algus_kpv": "01.03.2021", "staatus": "L", "staatus_tekstina": "Likvideerimisel"},
    {"algus_kpv": "15.06.2010", "staatus": "R", "staatus_tekstina": "Registrisse kantud"},
    {"algus_kpv": "20.11.2023", "staatus": "K", "staatus_tekstina": "Kustutatud"},
]


def test_the_status_is_the_latest_one_that_started_on_or_before_the_date():
    assert status_as_of(HISTORY, dt.date(2020, 12, 31)) == ("R", "Registrisse kantud")
    assert status_as_of(HISTORY, dt.date(2021, 3, 1)) == ("L", "Likvideerimisel")  # the first day counts
    assert status_as_of(HISTORY, dt.date(2021, 2, 28)) == ("R", "Registrisse kantud")
    assert status_as_of(HISTORY, dt.date(2026, 1, 1)) == ("K", "Kustutatud")


def test_a_date_before_the_whole_history_gets_the_earliest_status():
    assert status_as_of(HISTORY, dt.date(2000, 1, 1)) == ("R", "Registrisse kantud")


def test_an_empty_history_and_missing_fields_give_empty_text_not_an_error():
    assert status_as_of([], dt.date(2020, 12, 31)) == ("", "")
    assert status_as_of([{"algus_kpv": None}], dt.date(2020, 12, 31)) == ("", "")


def test_the_municipality_is_the_part_before_the_county():
    assert split_location("Harju maakond, Tallinn, Kesklinna linnaosa, Narva mnt 1") == ("", "Harju maakond")
    assert split_location("Narva mnt 1, Tallinn, Harju maakond") == ("Tallinn", "Harju maakond")
    assert split_location("Tartu linn,  Tartu maakond") == ("Tartu linn", "Tartu maakond")  # spaces are trimmed


def test_an_address_without_a_county_gives_no_location():
    assert split_location("Riga, Latvia") == ("", "")
    assert split_location("") == ("", "") and split_location(None) == ("", "")


def test_dates_are_day_month_year_and_empty_is_no_date():
    assert parse_date("31.12.2023") == dt.date(2023, 12, 31)
    assert parse_date("") is None and parse_date(None) is None
