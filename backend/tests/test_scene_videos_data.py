import pytest
from sqlalchemy.exc import IntegrityError

from models import Scene, SceneVideo, Project, Story
from schemas import SceneVideoCreate, SceneVideoUpdate, SceneVideoResponse, SceneVideoListResponse
from crud import (
    create_scene_video_upload,
    get_scene_video,
    get_scene_videos,
    count_scene_videos,
    set_primary_scene_video,
    delete_scene_video,
    _next_video_version,
)


def _make_scene(db_session):
    project = Project(title="Test Project")
    db_session.add(project)
    db_session.commit()
    story = Story(project_id=project.id, title="Test Story")
    db_session.add(story)
    db_session.commit()
    scene = Scene(story_id=story.id, scene_number=1, order_index=1, title="Scene 1")
    db_session.add(scene)
    db_session.commit()
    db_session.refresh(scene)
    return scene
# ---------------------------------------------------------------------------
# Model constraint tests
# ---------------------------------------------------------------------------


def test_unique_version_per_scene(db_session):
    scene = _make_scene(db_session)
    v1 = SceneVideo(scene_id=scene.id, version=1, file_path="videos/v1.mp4")
    db_session.add(v1)
    db_session.commit()

    v2 = SceneVideo(scene_id=scene.id, version=1, file_path="videos/v2.mp4")
    db_session.add(v2)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_version_must_be_positive(db_session):
    scene = _make_scene(db_session)
    v = SceneVideo(scene_id=scene.id, version=0, file_path="videos/v.mp4")
    db_session.add(v)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_status_must_be_valid(db_session):
    scene = _make_scene(db_session)
    v = SceneVideo(scene_id=scene.id, version=1, file_path="videos/v.mp4", status="invalid")
    db_session.add(v)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_primary_unique_per_scene(db_session):
    scene = _make_scene(db_session)
    v1 = SceneVideo(scene_id=scene.id, version=1, file_path="videos/v1.mp4", is_primary=True)
    v2 = SceneVideo(scene_id=scene.id, version=2, file_path="videos/v2.mp4", is_primary=True)
    db_session.add(v1)
    db_session.commit()
    db_session.add(v2)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_cascade_delete_on_scene(db_session):
    scene = _make_scene(db_session)
    v = SceneVideo(scene_id=scene.id, version=1, file_path="videos/v.mp4")
    db_session.add(v)
    db_session.commit()
    video_id = v.id

    db_session.delete(scene)
    db_session.commit()

    assert db_session.get(SceneVideo, video_id) is None


def test_create_video_record(db_session):
    scene = _make_scene(db_session)
    video = create_scene_video_upload(db_session, scene.id, "videos/v1.mp4")
    assert video.id is not None
    assert video.version == 1
    assert video.file_path == "videos/v1.mp4"
    assert video.is_primary is False
    assert video.status == "pending"


def test_incremental_versions(db_session):
    scene = _make_scene(db_session)
    v1 = create_scene_video_upload(db_session, scene.id, "videos/v1.mp4")
    v2 = create_scene_video_upload(db_session, scene.id, "videos/v2.mp4")
    assert v1.version == 1
    assert v2.version == 2


def test_get_video_by_id(db_session):
    scene = _make_scene(db_session)
    created = create_scene_video_upload(db_session, scene.id, "videos/v.mp4")
    fetched = get_scene_video(db_session, created.id)
    assert fetched is not None
    assert fetched.id == created.id


def test_get_video_missing(db_session):
    assert get_scene_video(db_session, 99999) is None


def test_list_videos_by_scene(db_session):
    scene = _make_scene(db_session)
    create_scene_video_upload(db_session, scene.id, "videos/v1.mp4")
    create_scene_video_upload(db_session, scene.id, "videos/v2.mp4")
    videos = get_scene_videos(db_session, scene.id)
    assert len(videos) == 2
    assert videos[0].version == 1
    assert videos[1].version == 2


def test_count_videos(db_session):
    scene = _make_scene(db_session)
    assert count_scene_videos(db_session, scene.id) == 0
    create_scene_video_upload(db_session, scene.id, "videos/v1.mp4")
    assert count_scene_videos(db_session, scene.id) == 1


def test_create_with_primary(db_session):
    scene = _make_scene(db_session)
    video = create_scene_video_upload(db_session, scene.id, "videos/v.mp4", is_primary=True)
    assert video.is_primary is True


def test_next_video_version(db_session):
    scene = _make_scene(db_session)
    assert _next_video_version(db_session, scene.id) == 1
    create_scene_video_upload(db_session, scene.id, "videos/v1.mp4")
    assert _next_video_version(db_session, scene.id) == 2


def test_set_primary_video(db_session):
    scene = _make_scene(db_session)
    v1 = create_scene_video_upload(db_session, scene.id, "videos/v1.mp4", is_primary=True)
    v2 = create_scene_video_upload(db_session, scene.id, "videos/v2.mp4")

    assert v1.is_primary is True
    assert v2.is_primary is False

    promoted = set_primary_scene_video(db_session, v2.id)
    assert promoted is not None
    assert promoted.is_primary is True

    db_session.refresh(v1)
    db_session.refresh(v2)
    assert v1.is_primary is False
    assert v2.is_primary is True

    primaries = [
        vid
        for vid in db_session.query(SceneVideo)
        .filter(SceneVideo.scene_id == scene.id, SceneVideo.is_primary.is_(True))
        .all()
    ]
    assert len(primaries) == 1
    assert primaries[0].id == v2.id


def test_set_primary_already_primary(db_session):
    scene = _make_scene(db_session)
    v1 = create_scene_video_upload(db_session, scene.id, "videos/v1.mp4", is_primary=True)
    promoted = set_primary_scene_video(db_session, v1.id)
    assert promoted is not None
    assert promoted.is_primary is True


def test_set_primary_missing(db_session):
    assert set_primary_scene_video(db_session, 99999) is None


def test_delete_video_record(db_session):
    scene = _make_scene(db_session)
    video = create_scene_video_upload(db_session, scene.id, "videos/v.mp4")
    assert delete_scene_video(db_session, video.id) is True
    db_session.commit()
    assert get_scene_video(db_session, video.id) is None


def test_delete_missing_video(db_session):
    assert delete_scene_video(db_session, 99999) is False


# ---------------------------------------------------------------------------
# Schema validation tests
# ---------------------------------------------------------------------------


def test_schema_create_valid():
    s = SceneVideoCreate(version=1, file_path="videos/v.mp4")
    assert s.version == 1
    assert s.file_path == "videos/v.mp4"
    assert s.status == "pending"
    assert s.is_primary is False


def test_schema_create_status_override():
    s = SceneVideoCreate(version=2, file_path="videos/v.mp4", status="completed", duration_seconds=30)
    assert s.status == "completed"
    assert s.duration_seconds == 30


def test_schema_create_invalid_status():
    with pytest.raises(ValueError):
        SceneVideoCreate(version=1, file_path="videos/v.mp4", status="unknown")


def test_schema_create_invalid_version():
    with pytest.raises(ValueError):
        SceneVideoCreate(version=0, file_path="videos/v.mp4")


def test_schema_create_traversal_path():
    with pytest.raises(ValueError):
        SceneVideoCreate(version=1, file_path="../etc/passwd")


def test_schema_update_valid():
    u = SceneVideoUpdate(status="completed", is_primary=True)
    assert u.status == "completed"
    assert u.is_primary is True


def test_schema_update_invalid_status():
    with pytest.raises(ValueError):
        SceneVideoUpdate(status="bogus")


def test_schema_update_traversal_path():
    with pytest.raises(ValueError):
        SceneVideoUpdate(file_path="../secret")


def test_schema_response_from_attributes(db_session):
    scene = _make_scene(db_session)
    video = create_scene_video_upload(db_session, scene.id, "videos/v.mp4", is_primary=True)
    resp = SceneVideoResponse.model_validate(video)
    assert resp.id == video.id
    assert resp.is_primary is True
    assert resp.file_path == "videos/v.mp4"
def test_scene_isolation_primary_switch(db_session):
    scene_a = _make_scene(db_session)
    project = Project(title="Test Project 2")
    db_session.add(project)
    db_session.commit()
    story = Story(project_id=project.id, title="Test Story 2")
    db_session.add(story)
    db_session.commit()
    scene_b = Scene(story_id=story.id, scene_number=1, order_index=1, title="Scene B")
    db_session.add(scene_b)
    db_session.commit()
    db_session.refresh(scene_b)

    a1 = create_scene_video_upload(db_session, scene_a.id, "videos/a1.mp4", is_primary=True)
    a2 = create_scene_video_upload(db_session, scene_a.id, "videos/a2.mp4")
    b1 = create_scene_video_upload(db_session, scene_b.id, "videos/b1.mp4", is_primary=True)

    set_primary_scene_video(db_session, a2.id)

    db_session.refresh(a1)
    db_session.refresh(a2)
    db_session.refresh(b1)

    assert a1.is_primary is False
    assert a2.is_primary is True
    assert b1.is_primary is True
