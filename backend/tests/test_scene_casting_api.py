from functools import wraps
import sys
import pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

import models
import database
from database import Base, get_db
from main import app
import crud

passed = []
failed = []

def check(name, condition):
    if condition:
        passed.append(name)
        print(f'  PASS: {name}')
    else:
        failed.append(name)
        print(f'  FAIL: {name}')

def restore_test_state(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        orig_session_local = database.SessionLocal
        orig_overrides = dict(app.dependency_overrides)
        try:
            return func(*args, **kwargs)
        finally:
            database.SessionLocal = orig_session_local
            app.dependency_overrides = orig_overrides
    return wrapper

@restore_test_state
def test_scene_casting_lifecycle():
    print('--- Test: scene casting lifecycle ---')
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    app.dependency_overrides[get_db] = lambda: TestingSessionLocal()
    database.SessionLocal = TestingSessionLocal

    db = TestingSessionLocal()
    proj = models.Project(title='Proj')
    db.add(proj)
    db.commit()
    db.refresh(proj)
    proj_id = proj.id
    story = models.Story(title='Story', project_id=proj_id)
    db.add(story)
    db.commit()
    db.refresh(story)
    story_id = story.id
    scene = models.Scene(title='Scene 1', story_id=story_id, scene_number=1, order_index=1)
    db.add(scene)
    db.commit()
    db.refresh(scene)
    scene_id = scene.id
    char = models.Character(name='Hero', project_id=proj_id, status='active')
    db.add(char)
    db.commit()
    db.refresh(char)
    char_id = char.id
    env = models.Environment(name='Forest', project_id=proj_id, status='active')
    db.add(env)
    db.commit()
    db.refresh(env)
    env_id = env.id
    db.close()

    client = TestClient(app)
    client.post(f'/api/stories/{story_id}/characters', json={'character_id': char_id})
    client.post(f'/api/stories/{story_id}/environments', json={'environment_id': env_id})

    resp = client.post(f'/api/scenes/{scene_id}/characters', json={'character_id': char_id})
    check('assign character returns 201', resp.status_code == 201 and resp.json()['created'] is True)

    resp = client.post(f'/api/scenes/{scene_id}/environments', json={'environment_id': env_id})
    check('assign environment returns 201', resp.status_code == 201 and resp.json()['created'] is True)

    resp = client.post(f'/api/scenes/{scene_id}/characters', json={'character_id': char_id})
    check('duplicate character assignment 200', resp.status_code == 200 and resp.json()['created'] is False)

    resp = client.post(f'/api/scenes/{scene_id}/environments', json={'environment_id': env_id})
    check('duplicate environment assignment 200', resp.status_code == 200 and resp.json()['created'] is False)
    engine.dispose()

@restore_test_state
def test_integrity_error_recovery():
    print('--- Test: IntegrityError recovery path ---')
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    database.SessionLocal = TestingSessionLocal

    db = TestingSessionLocal()
    proj = models.Project(title='Proj')
    db.add(proj)
    db.commit()
    db.refresh(proj)
    proj_id = proj.id
    story = models.Story(title='Story', project_id=proj_id)
    db.add(story)
    db.commit()
    db.refresh(story)
    story_id = story.id
    scene = models.Scene(title='Scene 1', story_id=story_id, scene_number=1, order_index=1)
    db.add(scene)
    db.commit()
    db.refresh(scene)
    scene_id = scene.id
    char = models.Character(name='Hero', project_id=proj_id, status='active')
    db.add(char)
    db.commit()
    db.refresh(char)
    char_id = char.id
    env = models.Environment(name='Forest', project_id=proj_id, status='active')
    db.add(env)
    db.commit()
    db.refresh(env)
    env_id = env.id
    db.add(models.StoryCharacter(story_id=story_id, character_id=char_id, project_id=proj_id))
    db.add(models.StoryEnvironment(story_id=story_id, environment_id=env_id, project_id=proj_id))
    db.commit()
    db.close()

    db_test = TestingSessionLocal()
    assoc, created = crud.assign_character_to_scene(db_test, scene_id, char_id)
    check('first character assign created=True', created is True)
    assoc2, created2 = crud.assign_character_to_scene(db_test, scene_id, char_id)
    check('second character assign via recovery created=False', created2 is False)
    db_test.close()

    db_test2 = TestingSessionLocal()
    env_assoc, env_created = crud.assign_environment_to_scene(db_test2, scene_id, env_id)
    check('first environment assign created=True', env_created is True)
    env_assoc2, env_created2 = crud.assign_environment_to_scene(db_test2, scene_id, env_id)
    check('second environment assign via recovery created=False', env_created2 is False)
    db_test2.close()
    engine.dispose()

if __name__ == '__main__':
    test_scene_casting_lifecycle()
    test_integrity_error_recovery()
    print(f'\n{len(passed)} passed, {len(failed)} failed')
    sys.exit(1 if failed else 0)
