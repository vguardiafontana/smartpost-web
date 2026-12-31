import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

import pytest
from app.core.dates import operation_date
from app.incidencias.model import Incident, RETURNS, ADDRESS, totals
from app.incidencias.history import History
from app.incidencias.team import Team
from app.web.incident_store import IncidentStore, Conflict

DAY=operation_date()


def example(guide="5200000",issue=97):
    return Incident(DAY.isoformat(),guide,issue,current=issue,phone="+5491100000000",driver="Chofer",
                    verified=True,identity="doc",address="Prueba 12",seller="Prueba",customer="Cliente")


def test_two_devices_reserve_once_and_sync_after_disconnect(tmp_path):
    store=IncidentStore(tmp_path/"shared.db")
    class MockTeam(Team):
        def request(self,path,body):
            if path=="auth/login":
                self.cookie="ok"
                return
            return {"records":store.exchange(body["module"],DAY,DAY,body["records"],reserve=body.get("reserve"))}
    team=MockTeam("test")
    row=example()
    def sync(db, reserve=None):
        team.sync(db,RETURNS,DAY,DAY,reserve)
    with closing(History(tmp_path/"one")) as one, closing(History(tmp_path/"two")) as two:
        one.save([row])
        sync(one)
        sync(two)
        assert two.read(RETURNS, DAY,DAY)[0].available
        ids=[uuid4().hex for _ in range(2)]
        def try_send(uid):
            try:
                action=dict(attempt=uid,phone=row.phone,guides=[row.guide],message="E1")
                store.exchange(RETURNS,DAY,DAY,reserve=action)
                return uid
            except Conflict:
                return ""
        with ThreadPoolExecutor(2) as pool:
            winners=list(filter(bool,pool.map(try_send,ids)))
        assert len(winners)==1
        uid=winners[0]
        one.reserve([row],uid,"E1",1)
        one.finish(uid,"sent","ref")
        sync(two)
        assert not two.read(RETURNS,DAY,DAY)[0].available
        sync(one)
        sync(two)
        assert two.read(RETURNS,DAY,DAY)[0].delivery=="sent"
        row.current=70
        one.save(one.read(RETURNS,DAY,DAY))
        new=two.read(RETURNS,DAY,DAY)[0]
        new.current=70
        two.save([new])
        sync(two)
        sync(one)
        assert totals(one.read(RETURNS,DAY,DAY))["total"]==0
        assert not try_send(uuid4().hex)


def test_old_returns_team_and_contact_scope(tmp_path):
    day=DAY-timedelta(days=20)
    data=IncidentStore(tmp_path/"shared")
    with closing(History(tmp_path/"pc")) as db:
        row=example()
        row.day=day.isoformat()
        db.save([row])
        db.reserve([row],uuid:="1"*32,"Original",1)
        db.finish(uuid,"sent",None)
        data.exchange(RETURNS,day,day,db.outgoing(RETURNS))
    with closing(History(tmp_path/"pc2")) as db:
        row=example(issue=119)
        db.save([row])
        db.receive(data.exchange(RETURNS,DAY,DAY,db.outgoing(RETURNS)))
        result=db.read(RETURNS,DAY,DAY)[0]
        assert result.notified and not result.available
        assert data.notices(["7600000"]) == []
        assert data.notices([row.guide])[0]["message"] == "Original"
        req=dict(attempt=uuid4().hex,phone=row.phone,guides=[row.guide],message="hola")
        with pytest.raises(Conflict):
            data.exchange(RETURNS,DAY,DAY,reserve=req)
        db.save([example(issue=48)])
        data.exchange(ADDRESS,DAY,DAY,db.outgoing(ADDRESS))
        data.exchange(ADDRESS,DAY,DAY,reserve=req)
        with pytest.raises(Conflict):
            data.exchange(ADDRESS,DAY,DAY,finish={**req,"status":"sent","attempt":"0"*32})
        items=data.exchange(ADDRESS,DAY,DAY,finish={**req,"status":"sent"})
        assert items[0]["delivery"]=="sent"


def test_private_sync_and_read(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from app.web.server import create_app
    import time
    monkeypatch.delenv("DATABASE_URL",raising=False)
    monkeypatch.setenv("SMARTPOST_DATA_DIR",str(tmp_path))
    monkeypatch.setenv("SMARTPOST_WEB_PIN","246810")
    monkeypatch.setenv("SMARTPOST_WEB_SESSION_SECRET","s"*48)
    app=create_app()
    with closing(History(tmp_path/"pc")) as db:
        db.save([example()])
        body={"module":RETURNS,"records":db.outgoing(RETURNS)}
        with TestClient(app,base_url="https://testserver") as client:
            for path in ("ops","incidents/sync"):
                assert client.post("/api/"+path,json=body).status_code==401
            client.post("/api/auth/login",json={"pin":"246810"}).raise_for_status()
            client.post("/api/incidents/sync",json=body).raise_for_status()
            job=client.post("/api/ops",json={"action":"incidents","module":RETURNS}).json()["job"]
            for _ in range(50):
                data=client.get("/api/ops/"+job).json()
                if not data.get("waiting"):break
                time.sleep(.04)
            assert data["counts"]["total"]==1
            assert "Seller: Prueba" in data["messages"][0]["text"]
            assert not data["rows"][0]["notified"]
