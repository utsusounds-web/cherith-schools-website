"""Start the school website:  python run.py   ->  http://127.0.0.1:5000   (admin: /admin)
   Phone on the same Wi-Fi:  python run.py --host 0.0.0.0"""
import argparse

from schoolsite import create_app

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5000)
    a = ap.parse_args()
    from schoolsite.operations import start_worker
    app = create_app()
    start_worker(app)
    app.run(host=a.host, port=a.port, threaded=True)
