"""User-owned avatar assets and durable live-session state."""
from __future__ import annotations
import hashlib
import json
import uuid
from pathlib import Path
from ai2apps.core import utc_now_text
from ai2apps.studio.repository import StudioRepositoryError

class AvatarRepository:
    def __init__(self,database,root):
        self.database=database;self.root=Path(root)
    @staticmethod
    def _scope(scope):return scope['actor_id'],scope['installation_id']
    def directory(self,scope,identifier):
        if not identifier.startswith('avasset_') or len(identifier)!=40 or any(c not in '0123456789abcdef' for c in identifier[8:]):
            raise StudioRepositoryError('avatar_not_found','Avatar asset not found',status_code=404)
        owner=hashlib.sha256(('\0'.join(self._scope(scope))).encode()).hexdigest()
        path=self.root/owner/identifier
        if not path.resolve().is_relative_to(self.root.resolve()):raise StudioRepositoryError('avatar_path_invalid','Invalid asset path')
        return path
    @staticmethod
    def _asset(row):
        return {'id':row['id'],'name':row['name'],'modelId':row['model_id'],'status':row['status'],
                'revision':row['revision'],'metadata':json.loads(row['metadata_json']),
                'error':json.loads(row['error_json']) if row['error_json'] else None,
                'createdAt':row['created_at'],'updatedAt':row['updated_at']}
    def asset(self,scope,identifier):
        with self.database.transaction() as db:
            row=db.execute('SELECT * FROM avatar_assets WHERE id=? AND actor_id=? AND installation_id=?',(identifier,*self._scope(scope))).fetchone()
        if row is None:raise StudioRepositoryError('avatar_not_found','Avatar asset not found',status_code=404)
        return self._asset(row)
    def assets(self,scope):
        with self.database.transaction() as db:
            rows=db.execute('SELECT * FROM avatar_assets WHERE actor_id=? AND installation_id=? ORDER BY created_at DESC LIMIT 200',self._scope(scope)).fetchall()
        return [self._asset(row) for row in rows]
    def create(self,scope,*,name,model_id,key,fingerprint):
        name=str(name).strip()
        if not 1<=len(name)<=120 or not isinstance(key,str) or not 1<=len(key)<=128:raise StudioRepositoryError('avatar_input_invalid','Name and idempotency key are required')
        identifier='avasset_'+uuid.uuid4().hex;now=utc_now_text()
        with self.database.transaction(write=True) as db:
            previous=db.execute('SELECT * FROM avatar_assets WHERE actor_id=? AND installation_id=? AND idempotency_key=?',(*self._scope(scope),key)).fetchone()
            if previous:
                if previous['request_hash']!=fingerprint:raise StudioRepositoryError('avatar_idempotency_conflict','This request key belongs to a different photo',status_code=409)
                return self._asset(previous),False
            db.execute('INSERT INTO avatar_assets(id,actor_id,installation_id,name,model_id,status,revision,metadata_json,error_json,idempotency_key,request_hash,created_at,updated_at) VALUES(?,?,?,?,?,\'draft\',1,\'{}\',NULL,?,?,?,?)',(identifier,*self._scope(scope),name,model_id,key,fingerprint,now,now))
        return self.asset(scope,identifier),True
    def update(self,scope,identifier,*,status=None,metadata=None,error=None,name=None,model_id=None):
        self.asset(scope,identifier)
        with self.database.transaction(write=True) as db:
            db.execute('UPDATE avatar_assets SET status=COALESCE(?,status),name=COALESCE(?,name),model_id=COALESCE(?,model_id),metadata_json=COALESCE(?,metadata_json),error_json=?,revision=revision+1,updated_at=? WHERE id=? AND actor_id=? AND installation_id=?',
                (status,name,model_id,None if metadata is None else json.dumps(metadata,allow_nan=False),None if error is None else json.dumps(error),utc_now_text(),identifier,*self._scope(scope)))
        return self.asset(scope,identifier)
    def rename(self,scope,identifier,name,expected_revision):
        name=name.strip()
        if not 1<=len(name)<=120:raise StudioRepositoryError('avatar_input_invalid','Name must contain 1–120 characters')
        self.asset(scope,identifier)
        with self.database.transaction(write=True) as db:
            changed=db.execute('UPDATE avatar_assets SET name=?,revision=revision+1,updated_at=? WHERE id=? AND actor_id=? AND installation_id=? AND revision=?',
                (name,utc_now_text(),identifier,*self._scope(scope),expected_revision)).rowcount
            if not changed:raise StudioRepositoryError('avatar_revision_conflict','Avatar changed; refresh before renaming',status_code=409)
        return self.asset(scope,identifier)
    def delete(self,scope,identifier):
        self.asset(scope,identifier)
        with self.database.transaction(write=True) as db:
            active=db.execute("SELECT 1 FROM avatar_live_sessions WHERE asset_id=? AND actor_id=? AND installation_id=? AND status IN ('starting','running','stopping')",(identifier,*self._scope(scope))).fetchone()
            if active:raise StudioRepositoryError('avatar_in_use','Stop the live session before deleting this asset',status_code=409)
            db.execute('DELETE FROM avatar_assets WHERE id=? AND actor_id=? AND installation_id=?',(identifier,*self._scope(scope)))
    def admit_build(self,scope,identifier,model_id):
        self.asset(scope,identifier)
        with self.database.transaction(write=True) as db:
            row=db.execute("SELECT status FROM avatar_assets WHERE id=? AND actor_id=? AND installation_id=?",(identifier,*self._scope(scope))).fetchone()
            if row['status'] in ('queued','creating','ready'):return False
            count=db.execute("SELECT count(*) FROM avatar_assets WHERE actor_id=? AND installation_id=? AND status IN ('queued','creating')",self._scope(scope)).fetchone()[0]
            if count>=2:raise StudioRepositoryError('avatar_queue_full','Wait for an existing asset task',status_code=429)
            db.execute("UPDATE avatar_assets SET status='queued',model_id=?,error_json=NULL,updated_at=? WHERE id=?",(model_id,utc_now_text(),identifier))
        return True
    def recover(self):
        with self.database.transaction(write=True) as db:
            error=json.dumps({'code':'host_restarted','message':'Host restarted; start a new task explicitly'})
            db.execute("UPDATE avatar_assets SET status='interrupted',error_json=?,updated_at=? WHERE status IN ('queued','creating')",(error,utc_now_text()))
            db.execute("UPDATE avatar_live_sessions SET status='interrupted',error_json=?,updated_at=? WHERE status IN ('starting','running','stopping')",(error,utc_now_text()))
    @staticmethod
    def _session(row):
        return {'id':row['id'],'assetId':row['asset_id'],'assetRevision':row['asset_revision'],
                'modelId':row['model_id'],'status':row['status'],'settings':json.loads(row['settings_json']),
                'error':json.loads(row['error_json']) if row['error_json'] else None,'createdAt':row['created_at'],'updatedAt':row['updated_at']}
    def sessions(self,scope):
        with self.database.transaction() as db:
            rows=db.execute('SELECT * FROM avatar_live_sessions WHERE actor_id=? AND installation_id=? ORDER BY created_at DESC LIMIT 20',self._scope(scope)).fetchall()
        return [self._session(row) for row in rows]
    def session(self,scope,identifier):
        with self.database.transaction() as db:
            row=db.execute('SELECT * FROM avatar_live_sessions WHERE id=? AND actor_id=? AND installation_id=?',(identifier,*self._scope(scope))).fetchone()
        return self._session(row) if row is not None else None
    def create_session(self,scope,*,asset,model_id,key,settings):
        if not isinstance(key,str) or not 1<=len(key)<=128:raise StudioRepositoryError('avatar_input_invalid','An idempotency key is required')
        encoded=json.dumps(settings,sort_keys=True,allow_nan=False)
        identifier='avlive_'+uuid.uuid4().hex;now=utc_now_text()
        with self.database.transaction(write=True) as db:
            row=db.execute('SELECT * FROM avatar_live_sessions WHERE actor_id=? AND installation_id=? AND idempotency_key=?',(*self._scope(scope),key)).fetchone()
            if row:
                if row['asset_id']!=asset['id'] or row['settings_json']!=encoded or row['model_id']!=model_id:raise StudioRepositoryError('avatar_idempotency_conflict','Live request key conflict',status_code=409)
                return self._session(row),False
            active=db.execute("SELECT 1 FROM avatar_live_sessions WHERE actor_id=? AND installation_id=? AND status IN ('starting','running','stopping')",self._scope(scope)).fetchone()
            if active:raise StudioRepositoryError('avatar_live_active','Stop the current live session first',status_code=409)
            db.execute("INSERT INTO avatar_live_sessions(id,actor_id,installation_id,asset_id,asset_revision,model_id,status,settings_json,idempotency_key,created_at,updated_at) VALUES(?,?,?,?,?,?,'starting',?,?,?,?)",(identifier,*self._scope(scope),asset['id'],asset['revision'],model_id,encoded,key,now,now))
        return self.session(scope,identifier),True
    def update_session(self,scope,identifier,status,error=None):
        with self.database.transaction(write=True) as db:
            db.execute('UPDATE avatar_live_sessions SET status=?,error_json=?,updated_at=? WHERE id=? AND actor_id=? AND installation_id=?',(status,None if error is None else json.dumps(error),utc_now_text(),identifier,*self._scope(scope)))
        return self.session(scope,identifier)
