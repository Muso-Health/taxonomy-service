from apps.api.app import create_app
from config.container import Container
from config.settings import Settings

container = Container.from_settings(Settings())
app = create_app(container)
