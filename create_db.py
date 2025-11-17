# create_db.py
from app import app, db

# create DB tables inside the app context
with app.app_context():
    db.create_all()
    print("DB created at:", app.config.get("SQLALCHEMY_DATABASE_URI"))

