import unittest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import IntegrityError
from backend.models import Base, Project, Story, Scene, Character, Environment, SceneCharacter, SceneEnvironment

class TestSceneAssetConstraints(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        @event.listens_for(self.engine, "connect")
        def set_sqlite_pragma(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        Base.metadata.create_all(self.engine)
        Session = sessionmaker(bind=self.engine)
        self.session = Session()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_story_mismatch_rejection(self):
        project = Project(title="Project")
        self.session.add(project)
        self.session.commit()

        story1 = Story(project_id=project.id, title="Story 1")
        story2 = Story(project_id=project.id, title="Story 2")
        self.session.add_all([story1, story2])
        self.session.commit()

        scene = Scene(story_id=story1.id, scene_number=1, order_index=1, title="Scene in Story 1")
        self.session.add(scene)
        self.session.commit()
        scene_id = scene.id

        char = Character(project_id=project.id, name="Hero")
        env = Environment(project_id=project.id, name="Castle")
        self.session.add_all([char, env])
        self.session.commit()
        char_id = char.id
        env_id = env.id

        # 1. Test SceneCharacter with mismatched story_id (story2 instead of story1)
        scene_char = SceneCharacter(
            scene_id=scene_id,
            character_id=char_id,
            story_id=story2.id,  # Mismatched!
            project_id=project.id
        )
        self.session.add(scene_char)
        with self.assertRaises(IntegrityError):
            self.session.commit()
        self.session.rollback()

        # 2. Test SceneEnvironment with mismatched story_id
        scene_env = SceneEnvironment(
            scene_id=scene_id,
            environment_id=env_id,
            story_id=story2.id,  # Mismatched!
            project_id=project.id
        )
        self.session.add(scene_env)
        with self.assertRaises(IntegrityError):
            self.session.commit()
        self.session.rollback()

    def test_project_mismatch_rejection(self):
        proj1 = Project(title="Project 1")
        proj2 = Project(title="Project 2")
        self.session.add_all([proj1, proj2])
        self.session.commit()

        story1 = Story(project_id=proj1.id, title="Story 1")
        self.session.add(story1)
        self.session.commit()

        scene = Scene(story_id=story1.id, scene_number=1, order_index=1, title="Scene 1")
        self.session.add(scene)
        self.session.commit()
        scene_id = scene.id

        char2 = Character(project_id=proj2.id, name="Alien") # Belongs to proj2
        env2 = Environment(project_id=proj2.id, name="Station") # Belongs to proj2
        self.session.add_all([char2, env2])
        self.session.commit()
        char2_id = char2.id
        env2_id = env2.id

        # 1. Test SceneCharacter with mismatched project_id / character from proj2
        scene_char = SceneCharacter(
            scene_id=scene_id,
            character_id=char2_id,
            story_id=story1.id,
            project_id=proj1.id  # Mismatched with char2's project
        )
        self.session.add(scene_char)
        with self.assertRaises(IntegrityError):
            self.session.commit()
        self.session.rollback()

        # 2. Test SceneEnvironment with mismatched project_id / environment from proj2
        scene_env = SceneEnvironment(
            scene_id=scene_id,
            environment_id=env2_id,
            story_id=story1.id,
            project_id=proj1.id  # Mismatched with env2's project
        )
        self.session.add(scene_env)
        with self.assertRaises(IntegrityError):
            self.session.commit()
        self.session.rollback()

    def test_duplicate_assignment_rejection(self):
        project = Project(title="Project")
        self.session.add(project)
        self.session.commit()

        story = Story(project_id=project.id, title="Story")
        self.session.add(story)
        self.session.commit()

        scene = Scene(story_id=story.id, scene_number=1, order_index=1, title="Scene")
        self.session.add(scene)
        self.session.commit()
        scene_id = scene.id

        char = Character(project_id=project.id, name="Hero")
        env = Environment(project_id=project.id, name="Castle")
        self.session.add_all([char, env])
        self.session.commit()
        char_id = char.id
        env_id = env.id

        story_id = story.id
        project_id = project.id

        # 1. Duplicate SceneCharacter
        sc1 = SceneCharacter(scene_id=scene_id, character_id=char_id, story_id=story_id, project_id=project_id)
        self.session.add(sc1)
        self.session.commit()

        sc2 = SceneCharacter(scene_id=scene_id, character_id=char_id, story_id=story_id, project_id=project_id)
        self.session.add(sc2)
        with self.assertRaises(IntegrityError):
            self.session.commit()
        self.session.rollback()

        # 2. Duplicate SceneEnvironment
        se1 = SceneEnvironment(scene_id=scene_id, environment_id=env_id, story_id=story_id, project_id=project_id)
        self.session.add(se1)
        self.session.commit()

        se2 = SceneEnvironment(scene_id=scene_id, environment_id=env_id, story_id=story_id, project_id=project_id)
        self.session.add(se2)
        with self.assertRaises(IntegrityError):
            self.session.commit()
        self.session.rollback()

    def test_original_valid_associations_and_cascade(self):
        project = Project(title="Test Project")
        self.session.add(project)
        self.session.commit()

        story = Story(project_id=project.id, title="Test Story")
        self.session.add(story)
        self.session.commit()

        scene = Scene(story_id=story.id, scene_number=1, order_index=1, title="Opening Scene")
        self.session.add(scene)
        self.session.commit()

        character = Character(project_id=project.id, name="Hero")
        environment = Environment(project_id=project.id, name="Castle")
        self.session.add_all([character, environment])
        self.session.commit()

        scene_char = SceneCharacter(
            scene_id=scene.id,
            character_id=character.id,
            story_id=story.id,
            project_id=project.id
        )
        scene_env = SceneEnvironment(
            scene_id=scene.id,
            environment_id=environment.id,
            story_id=story.id,
            project_id=project.id
        )
        self.session.add_all([scene_char, scene_env])
        self.session.commit()

        self.session.refresh(scene)
        self.assertEqual(len(scene.character_associations), 1)
        self.assertEqual(scene.character_associations[0].character.name, "Hero")
        self.assertEqual(len(scene.environment_associations), 1)
        self.assertEqual(scene.environment_associations[0].environment.name, "Castle")

        # Test delete cascade
        self.session.delete(scene)
        self.session.commit()

        self.assertEqual(self.session.query(SceneCharacter).count(), 0)
        self.assertEqual(self.session.query(SceneEnvironment).count(), 0)
        self.assertEqual(self.session.query(Character).count(), 1)
        self.assertEqual(self.session.query(Environment).count(), 1)

if __name__ == "__main__":
    unittest.main()
