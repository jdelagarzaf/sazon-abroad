from app import app


def spanish_client():
    browser = app.test_client()
    with browser.session_transaction() as session:
        session["preferences"] = {"language": "es"}
    return browser
