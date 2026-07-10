from app.config.settings import AppSettings
from app.ui.login_window import LoginWindow


def main() -> None:
    settings = AppSettings.load()
    window = LoginWindow(settings)
    dashboard_context = window.run()

    if dashboard_context:
        from app.ui.dashboard_window import run_dashboard

        run_dashboard(settings, dashboard_context)
