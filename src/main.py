from apps.api.app import create_app
from config.container import Container
from config.settings import Settings

settings = Settings()
container = Container.from_settings(settings)
app = create_app(container, cors_allowed_origins=settings.cors_allowed_origins)
