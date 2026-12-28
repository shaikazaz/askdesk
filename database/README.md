# Database files

```text
database/
├── migrations/        Alembic: one file per change of the tables
│   ├── env.py         connects Alembic to the models in backend/app/models
│   └── versions/      0001 to 0019, in order
└── seeds/demo_docs/   13 fictional college documents, and demo_docs.json that describes them
```

What is **not** here: the models and the connection code. They are part of the backend
(`backend/app/models/`, `backend/app/database/`), and there is only one copy.

- Alembic is started from the backend (`backend/alembic.ini` points here).
- The demo PDFs are made by `backend/scripts/make_demo_docs.py` and `make_demo_circulars.py`. A test
  checks that they match the scripts, so change the scripts, not the PDFs.
- Never put a database dump or a real college document into this folder.

Tables, commands and Redis: [docs/DATABASE.md](../docs/DATABASE.md).
