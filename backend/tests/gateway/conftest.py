from contextlib import ExitStack

import pytest
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.gateway.main import build
from app.gateway.mock import app as mock
from app.gateway.mock import controls
from app.main import app as control
from tests.isolation import isolated

from .support import client, seed, server


@pytest.fixture(scope="package")
def lab():
    with isolated() as db, ExitStack() as stack:

        def session():
            with Session(db, expire_on_commit=False) as s:
                yield s

        control.dependency_overrides[get_db] = session
        stack.callback(control.dependency_overrides.clear)
        stack.enter_context(server(mock, 18210))
        gateway = build(db)
        stack.enter_context(server(gateway, 18280))
        stack.enter_context(server(control, 18282))
        yield db, gateway.state.gateway


@pytest.fixture
def inference(lab):
    db, _rt = lab
    uid, kid, h, _ = seed(db)
    controls.mode = "normal"
    controls.delay = 0.04
    controls.gate = None
    with client() as c:
        try:
            yield c, db, uid, kid, h
        finally:
            if controls.gate:
                controls.gate.set()
            controls.mode = "normal"
            controls.gate = None
            controls.delay = 0.04
