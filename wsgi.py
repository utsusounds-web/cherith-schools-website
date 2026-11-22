from schoolsite import create_app

from schoolsite.operations import start_worker

app = create_app()
start_worker(app)
