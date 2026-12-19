/**
 * Story Generator page.
 *
 * Full story generation workflow:
 *   1. User picks a project, enters a premise, language, target duration and
 *      scene count, then clicks "Generate Story".
 *   2. POST /api/ai/generate-story produces a draft story + scenes (no DB write).
 *   3. The generated content is shown in an editable review panel; the user may
 *      edit any field before saving.
 *   4. POST /api/stories/save-generated persists the reviewed story and all its
 *      scenes in a single backend transaction.
 *
 * User edits are preserved until the user explicitly generates another story or
 * clears the draft. No dependencies beyond the existing API client are added.
 */

import {
  useState,
  useCallback,
  useEffect,
  useMemo,
  type ChangeEvent,
  type FormEvent,
} from 'react';
import type {
  Project,
  StoryLanguage,
  StoryStatus,
  GeneratedScene,
  StoryGenerationRequest,
  StoryGenerationResponse,
  StorySaveRequest,
  StoryResponse,
  ApiErrorBody,
} from '@/types';
import {
  fetchProjects,
  generateStory,
  saveGeneratedStory,
  ApiError,
} from '@/api/client';
import './Story.css';

const DEFAULT_SCENE_COUNT = 6;
const DEFAULT_TARGET_DURATION = 60;

const LANGUAGES: { value: StoryLanguage; label: string }[] = [
  { value: 'en', label: 'English' },
  { value: 'fil', label: 'Filipino' },
  { value: 'mixed', label: 'Mixed' },
];

const INITIAL_FORM = {
  premise: '',
  project_id: 0,
  language: 'en' as StoryLanguage,
  target_duration_seconds: DEFAULT_TARGET_DURATION,
  scene_count: DEFAULT_SCENE_COUNT,
};

const INITIAL_DRAFT: StorySaveRequest = {
  project_id: 0,
  title: '',
  hook: null,
  theme: null,
  language: 'en',
  status: 'draft',
  estimated_duration_seconds: DEFAULT_TARGET_DURATION,
  scenes: [],
};

export function Story() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectsLoading, setProjectsLoading] = useState(true);
  const [projectsError, setProjectsError] = useState<string | null>(null);

  const [form, setForm] = useState({ ...INITIAL_FORM });

  const [generating, setGenerating] = useState(false);
  const [generateError, setGenerateError] = useState<string | null>(null);

  const [draft, setDraft] = useState<StorySaveRequest>({ ...INITIAL_DRAFT });

  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null);
  const [savedStory, setSavedStory] = useState<StoryResponse | null>(null);

  const [view, setView] = useState<'form' | 'review' | 'saved'>('form');

  const [collapsedScenes, setCollapsedScenes] = useState<Set<number>>(new Set());

  const loadProjects = useCallback(async () => {
    setProjectsLoading(true);
    setProjectsError(null);
    try {
      const data = await fetchProjects();
      setProjects(data.projects);
    } catch (err) {
      setProjectsError(
        err instanceof ApiError
          ? `Failed to load projects: ${(err.body as ApiErrorBody)?.detail || err.status}`
          : 'Failed to load projects'
      );
    } finally {
      setProjectsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadProjects();
  }, [loadProjects]);

  const handleInputChange = useCallback(
    (e: ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => {
      const { name, value, type } = e.target;
      setForm((prev) => {
        const next: Record<string, unknown> = { ...prev };
        if (type === 'number') {
          next[name] = value === '' ? 0 : Number(value);
        } else {
          next[name] = value;
        }
        return next as typeof INITIAL_FORM;
      });
    },
    []
  );

  const handleClear = useCallback(() => {
    setForm({ ...INITIAL_FORM });
    setDraft({ ...INITIAL_DRAFT });
    setCollapsedScenes(new Set());
    setView('form');
    setGenerateError(null);
    setSaveError(null);
    setSaveSuccess(null);
    setSavedStory(null);
  }, []);

  const handleDraftChange = useCallback(
    (field: keyof StorySaveRequest, value: unknown) => {
      setDraft((prev) => ({ ...prev, [field]: value }));
    },
    []
  );

  const handleSceneFieldChange = useCallback(
    (sceneIndex: number, field: keyof GeneratedScene, value: unknown) => {
      setDraft((prev) => ({
        ...prev,
        scenes: prev.scenes.map((scene, i) =>
          i === sceneIndex ? { ...scene, [field]: value } : scene
        ),
      }));
    },
    []
  );

  const handleDialogueLineChange = useCallback(
    (sceneIndex: number, lang: 'en' | 'filipino', lineIndex: number, value: string) => {
      setDraft((prev) => {
        const scenes = [...prev.scenes];
        const scene = scenes[sceneIndex];
        const key = lang === 'en' ? 'dialogue_en' : 'dialogue_filipino';
        const lines = scene[key] ?? [];
        const nextLines = [...lines];
        nextLines[lineIndex] = value;
        scenes[sceneIndex] = { ...scene, [key]: nextLines };
        return { ...prev, scenes };
      });
    },
    []
  );

  const addDialogueLine = useCallback((sceneIndex: number, lang: 'en' | 'filipino') => {
    setDraft((prev) => {
      const scenes = [...prev.scenes];
      const scene = scenes[sceneIndex];
      const key = lang === 'en' ? 'dialogue_en' : 'dialogue_filipino';
      const lines = scene[key] ?? [];
      scenes[sceneIndex] = { ...scene, [key]: [...lines, ''] };
      return { ...prev, scenes };
    });
  }, []);

  const removeDialogueLine = useCallback(
    (sceneIndex: number, lang: 'en' | 'filipino', lineIndex: number) => {
      setDraft((prev) => {
        const scenes = [...prev.scenes];
        const scene = scenes[sceneIndex];
        const key = lang === 'en' ? 'dialogue_en' : 'dialogue_filipino';
        const lines = scene[key] ?? [];
        const nextLines = lines.filter((_, i) => i !== lineIndex);
        scenes[sceneIndex] = { ...scene, [key]: nextLines.length === 0 ? null : nextLines };
        return { ...prev, scenes };
      });
    },
    []
  );

  const toggleSceneCollapse = useCallback((sceneIndex: number) => {
    setCollapsedScenes((prev) => {
      const next = new Set(prev);
      if (next.has(sceneIndex)) next.delete(sceneIndex);
      else next.add(sceneIndex);
      return next;
    });
  }, []);

  // --- Generate story ---
  const handleGenerate = useCallback(async (e: FormEvent) => {
    e.preventDefault();
    setGenerateError(null);
    setSaveError(null);
    setSaveSuccess(null);
    setSavedStory(null);

    if (!form.project_id || form.project_id <= 0) {
      setGenerateError('Please select a project.');
      return;
    }
    if (!form.premise || form.premise.trim().length === 0) {
      setGenerateError('Please enter a story premise.');
      return;
    }
    if (form.scene_count < 5 || form.scene_count > 8) {
      setGenerateError('Scene count must be between 5 and 8.');
      return;
    }

    const request: StoryGenerationRequest = {
      premise: form.premise.trim(),
      language: form.language,
      target_duration_seconds: form.target_duration_seconds,
      scene_count: form.scene_count,
    };

    setGenerating(true);
    try {
      const response: StoryGenerationResponse = await generateStory(request);

      const nextDraft: StorySaveRequest = {
        project_id: form.project_id,
        title: response.title,
        hook: response.hook ?? null,
        theme: response.theme ?? null,
        language: response.language,
        status: 'draft',
        estimated_duration_seconds: response.estimated_duration_seconds,
        scenes: response.scenes.map((scene) => ({
          scene_number: scene.scene_number,
          order_index: scene.order_index,
          title: scene.title,
          description: scene.description ?? null,
          dialogue_en: scene.dialogue_en ?? null,
          dialogue_filipino: scene.dialogue_filipino ?? null,
          duration_seconds: scene.duration_seconds ?? null,
          visual_prompt: scene.visual_prompt ?? null,
          audio_cues: scene.audio_cues ?? null,
          status: scene.status ?? 'pending',
        })),
      };

      setDraft(nextDraft);
      setView('review');
    } catch (err) {
      setGenerateError(
        err instanceof ApiError
          ? `Generation failed: ${(err.body as ApiErrorBody)?.detail || err.status}`
          : 'Failed to generate story'
      );
    } finally {
      setGenerating(false);
    }
  }, [form]);

  // --- Save story ---
  const handleSave = useCallback(async (e: FormEvent) => {
    e.preventDefault();
    if (saving) return;

    setSaveError(null);
    setSaveSuccess(null);

    if (!draft.title || draft.title.trim().length === 0) {
      setSaveError('Story title is required.');
      return;
    }
    if (!draft.project_id || draft.project_id <= 0) {
      setSaveError('Please select a project.');
      return;
    }
    if (!draft.scenes || draft.scenes.length === 0) {
      setSaveError('At least one scene is required.');
      return;
    }

    const payload: StorySaveRequest = {
      project_id: draft.project_id,
      title: draft.title.trim(),
      hook: draft.hook?.trim() || null,
      theme: draft.theme?.trim() || null,
      language: draft.language,
      status: draft.status || 'draft',
      estimated_duration_seconds: draft.estimated_duration_seconds ?? 0,
      scenes: draft.scenes.map((scene) => ({
        scene_number: scene.scene_number,
        order_index: scene.order_index,
        title: scene.title.trim(),
        description: scene.description?.trim() || null,
        dialogue_en: scene.dialogue_en ?? null,
        dialogue_filipino: scene.dialogue_filipino ?? null,
        duration_seconds: scene.duration_seconds ?? null,
        visual_prompt: scene.visual_prompt?.trim() || null,
        audio_cues: scene.audio_cues?.trim() || null,
        status: scene.status || 'pending',
      })),
    };

    setSaving(true);
    try {
      const saved: StoryResponse = await saveGeneratedStory(payload);
      setSavedStory(saved);
      setSaveSuccess('Story saved successfully.');
      setView('saved');
    } catch (err) {
      setSaveError(
        err instanceof ApiError
          ? `Failed to save story: ${(err.body as ApiErrorBody)?.detail || err.status}`
          : 'Failed to save story'
      );
    } finally {
      setSaving(false);
    }
  }, [draft, saving]);

  // --- Derived values ---
  const totalSceneDuration = useMemo(() => {
    return draft.scenes.reduce((sum, s) => sum + (s.duration_seconds ?? 0), 0);
  }, [draft.scenes]);

  const projectOptions = useMemo(() => projects, [projects]);

  // ==================================================================
  // RENDER
  // ==================================================================

  // Loading projects state.
  if (projectsLoading) {
    return (
      <main className="page-container">
        <div className="empty-state">
          <p>Loading projects...</p>
        </div>
      </main>
    );
  }

  // No projects available — user must create one first.
  if (projects.length === 0) {
    return (
      <main className="page-container">
        <header className="story-header">
          <h1 className="page-title">Story Generator</h1>
          <p className="page-description">
            Generate original story concepts and scripts for your Roblox reels.
          </p>
        </header>
        <div className="section-card empty-state">
          <p>
            No projects found. Create a project first, then return here to
            generate a story.
          </p>
        </div>
      </main>
    );
  }

  // ==================================================================
  // SAVED view
  // ==================================================================
  if (view === 'saved' && savedStory) {
    return (
      <main className="page-container story-page">
        <div className="page-actions">
          <button className="btn-secondary" type="button" onClick={handleClear}>
            Generate Another Story
          </button>
        </div>
        <header className="story-header">
          <h1 className="page-title">Story Saved</h1>
          <p className="page-description">
            Your reviewed story and scenes have been persisted to the project.
          </p>
        </header>

        {saveError && <div className="alert alert-error">{saveError}</div>}
        {saveSuccess && <div className="alert alert-success">{saveSuccess}</div>}

        <div className="save-result">
          <h3>Saved Story</h3>
          <p>
            Story <strong>{savedStory.title}</strong> was saved to project
            <strong>#{savedStory.project_id}</strong> with{' '}
            {savedStory.scenes.length} scene{savedStory.scenes.length !== 1 ? 's' : ''}.
          </p>
          <div className="story-id-badge">Story ID: #{savedStory.id}</div>

          <div className="save-actions">
            <button
              className="btn-secondary"
              type="button"
              onClick={() => {
                window.location.hash = `/stories/${savedStory.id}`;
              }}
            >
              View Saved Story
            </button>
            <button className="btn-secondary" type="button" onClick={handleClear}>
              Generate Another Story
            </button>
          </div>
        </div>
      </main>
    );
  }

  // ==================================================================
  // FORM view (generator form)
  // ==================================================================
  if (view === 'form') {
    return (
      <main className="page-container story-page">
        <div className="page-actions">
          <button className="btn-secondary" type="button" onClick={handleClear}>
            Clear Draft
          </button>
        </div>
        <header className="story-header">
          <h1 className="page-title">Story Generator</h1>
          <p className="page-description">
            Enter a story premise and generate a structured story with scenes
            using AI. Review and edit the result before saving it to a project.
          </p>
        </header>

        {generateError && <div className="alert alert-error">{generateError}</div>}

        <form className="generator-form" onSubmit={handleGenerate}>
          <div className="section-card">
            <h2 className="section-title">Story Premise</h2>
            <div className="form-group">
              <label htmlFor="premise">Story Premise <span className="required">*</span></label>
              <textarea
                id="premise"
                name="premise"
                value={form.premise}
                onChange={handleInputChange}
                rows={5}
                placeholder="e.g. A young Roblox builder discovers a hidden portal to a blocky world..."
                disabled={generating}
              />
              <p className="form-hint">Describe the story you want to generate (1-2000 characters).</p>
            </div>
          </div>

          <div className="section-card">
            <h2 className="section-title">Settings</h2>
            <div className="form-group">
              <label htmlFor="project_id">Project <span className="required">*</span></label>
              <select
                id="project_id"
                name="project_id"
                value={String(form.project_id)}
                onChange={handleInputChange}
                disabled={generating || projectsError !== null}
              >
                <option value="">Select a project</option>
                {projectOptions.map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.title}
                  </option>
                ))}
              </select>
              {projectsError && <span className="form-error">{projectsError}</span>}
              <p className="form-hint">The generated story will be saved to this project.</p>
            </div>

            <div className="form-group">
              <label htmlFor="language">Language</label>
              <select
                id="language"
                name="language"
                value={form.language}
                onChange={handleInputChange}
                disabled={generating}
              >
                {LANGUAGES.map((lang) => (
                  <option key={lang.value} value={lang.value}>
                    {lang.label}
                  </option>
                ))}
              </select>
              <p className="form-hint">Dialogue language for the generated scenes.</p>
            </div>

            <div className="form-group">
              <label htmlFor="target_duration_seconds">Target Duration (seconds)</label>
              <input
                id="target_duration_seconds"
                name="target_duration_seconds"
                type="number"
                value={form.target_duration_seconds}
                onChange={handleInputChange}
                min="30"
                max="300"
                disabled={generating}
              />
              <p className="form-hint">Total target duration in seconds (30-300). Default 60.</p>
            </div>

            <div className="form-group">
              <label htmlFor="scene_count">Scene Count</label>
              <select
                id="scene_count"
                name="scene_count"
                value={form.scene_count}
                onChange={handleInputChange}
                disabled={generating}
              >
                {[5, 6, 7, 8].map((n) => (
                  <option key={n} value={n}>
                    {n} scene{n !== 1 ? 's' : ''}
                  </option>
                ))}
              </select>
              <p className="form-hint">Number of scenes to generate (5-8). Default 6.</p>
            </div>
          </div>

          <div className="generate-actions">
            <button
              type="submit"
              className="btn-generate"
              disabled={generating || projectsError !== null || form.project_id <= 0}
            >
              {generating ? (
                <>
                  <svg className="spinner" style={{ width: 20, height: 20 }} viewBox="0 0 24 24">
                    <circle cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" fill="none" strokeLinecap="round" />
                  </svg>
                  Generating...
                </>
              ) : (
                <>Generate Story</>
              )}
            </button>
            <button
              type="button"
              className="btn-clear"
              disabled={generating}
              onClick={handleClear}
            >
              Clear Draft
            </button>
          </div>
        </form>
      </main>
    );
  }

  // ==================================================================
  // REVIEW view (editable generated story)
  // ==================================================================
  // view === 'review'
  return (
    <main className="page-container story-page">
      <div className="page-actions">
        <button className="btn-secondary" type="button" onClick={() => setView('form')}>
          ← Edit Generator Settings
        </button>
        <button className="btn-secondary" type="button" onClick={handleClear}>
          Clear Draft
        </button>
      </div>
      <header className="story-header">
        <h1 className="page-title">Review Generated Story</h1>
        <p className="page-description">
          Review and edit the AI-generated story before saving. Scene sections are
          collapsible; your edits are preserved until you generate a new story or
          clear the draft.
        </p>
      </header>

      {saveError && <div className="alert alert-error">{saveError}</div>}
      {saveSuccess && <div className="alert alert-success">{saveSuccess}</div>}

      <div className="review-section">
        <div className="section-card">
          <h2 className="section-title">Story Details</h2>
          <div className="form-group">
            <label htmlFor="draft-title">Story Title <span className="required">*</span></label>
            <input
              id="draft-title"
              name="draft-title"
              type="text"
              value={draft.title}
              onChange={(e) => handleDraftChange('title', e.target.value)}
              disabled={saving}
              autoFocus
            />
          </div>
          <div className="form-group">
            <label htmlFor="draft-hook">Hook</label>
            <input
              id="draft-hook"
              name="draft-hook"
              type="text"
              value={draft.hook ?? ''}
              onChange={(e) => handleDraftChange('hook', e.target.value || null)}
              disabled={saving}
              placeholder="One-sentence story hook"
            />
            <p className="form-hint">A compelling opening hook for the story.</p>
          </div>
          <div className="form-group">
            <label htmlFor="draft-theme">Theme</label>
            <input
              id="draft-theme"
              name="draft-theme"
              type="text"
              value={draft.theme ?? ''}
              onChange={(e) => handleDraftChange('theme', e.target.value || null)}
              disabled={saving}
              placeholder="Story theme/tone (max 100 characters)"
            />
            <p className="form-hint">Optional story theme or tone.</p>
          </div>
          <div className="form-group">
            <label htmlFor="draft-language">Language</label>
            <select
              id="draft-language"
              name="draft-language"
              value={draft.language}
              onChange={(e) => handleDraftChange('language', e.target.value as StoryLanguage)}
              disabled={saving}
            >
              {LANGUAGES.map((lang) => (
                <option key={lang.value} value={lang.value}>
                  {lang.label}
                </option>
              ))}
            </select>
          </div>
          <div className="form-group">
            <label htmlFor="draft-duration">Estimated Duration (seconds)</label>
            <input
              id="draft-duration"
              name="draft-duration"
              type="number"
              value={draft.estimated_duration_seconds}
              onChange={(e) =>
                handleDraftChange(
                  'estimated_duration_seconds',
                  e.target.value === '' ? 0 : Number(e.target.value)
                )
              }
              min="0"
              disabled={saving}
            />
            <p className="form-hint">Target total duration in seconds.</p>
          </div>
          <div className="form-group">
            <label htmlFor="draft-status">Status</label>
            <select
              id="draft-status"
              name="draft-status"
              value={draft.status || 'draft'}
              onChange={(e) => handleDraftChange('status', e.target.value as StoryStatus)}
              disabled={saving}
            >
              <option value="draft">Draft</option>
              <option value="generating">Generating</option>
              <option value="completed">Completed</option>
              <option value="failed">Failed</option>
            </select>
          </div>
        </div>
        <div className="section-card">
          <h2 className="section-title">
            Scenes ({draft.scenes.length})
            {totalSceneDuration > 0 && ` · ~{totalSceneDuration}s`}
          </h2>
          <div className="review-actions">
            <button
              type="button"
              className="btn-secondary btn-clear-review"
              disabled={saving}
              onClick={handleClear}
            >
              Clear Draft
            </button>
          </div>
          <div className="scene-list">
            {draft.scenes.map((scene, idx) => (
              <div key={scene.order_index ?? idx} className="scene-card">
                <div
                  className={`scene-header${collapsedScenes.has(idx) ? ' collapsed' : ''}`}
                  onClick={() => toggleSceneCollapse(idx)}
                >
                  <span className="scene-number">{scene.scene_number}</span>
                  <span className="scene-title-text">{scene.title}</span>
                  <span className="scene-toggle">{collapsedScenes.has(idx) ? '▸' : '▾'}</span>
                </div>
                <div className="scene-body">
                  <div className="form-group full-width">
                    <label htmlFor={`scene-title-${scene.order_index ?? idx}`}>
                      Scene Title
                    </label>
                    <input
                      id={`scene-title-${scene.order_index ?? idx}`}
                      value={scene.title}
                      onChange={(e) => handleSceneFieldChange(idx, 'title', e.target.value)}
                      disabled={saving}
                    />
                  </div>
                  <div className="form-group full-width">
                    <label htmlFor={`scene-description-${scene.order_index ?? idx}`}>
                      Description
                    </label>
                    <textarea
                      id={`scene-description-${scene.order_index ?? idx}`}
                      value={scene.description ?? ''}
                      onChange={(e) =>
                        handleSceneFieldChange(idx, 'description', e.target.value || null)
                      }
                      rows={2}
                      disabled={saving}
                      placeholder="Scene summary"
                    />
                  </div>
                  <div className="form-group full-width">
                    <label>English Dialogue</label>
                    {(scene.dialogue_en ?? []).map((line, li) => (
                      <div
                        key={li}
                        className="dialogue-group"
                        style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}
                      >
                        <input
                          value={line}
                          onChange={(e) => handleDialogueLineChange(idx, 'en', li, e.target.value)}
                          disabled={saving}
                          placeholder="English line"
                          style={{ flex: 1 }}
                        />
                        <button
                          type="button"
                          onClick={() => removeDialogueLine(idx, 'en', li)}
                          disabled={saving}
                          className="icon-btn"
                          title="Remove line"
                          style={{ padding: 4, color: '#ef4444' }}
                        >
                          ✕
                        </button>
                      </div>
                    ))}
                    <button
                      type="button"
                      onClick={() => addDialogueLine(idx, 'en')}
                      disabled={saving}
                      className="btn-secondary"
                      style={{ padding: '6px 12px', fontSize: 12 }}
                    >
                      + Add English line
                    </button>
                  </div>
                  <div className="form-group full-width">
                    <label>Filipino Dialogue</label>
                    {(scene.dialogue_filipino ?? []).map((line, li) => (
                      <div
                        key={li}
                        className="dialogue-group"
                        style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}
                      >
                        <input
                          value={line}
                          onChange={(e) => handleDialogueLineChange(idx, 'filipino', li, e.target.value)}
                          disabled={saving}
                          placeholder="Filipino line"
                          style={{ flex: 1 }}
                        />
                        <button
                          type="button"
                          onClick={() => removeDialogueLine(idx, 'filipino', li)}
                          disabled={saving}
                          className="icon-btn"
                          title="Remove line"
                          style={{ padding: 4, color: '#ef4444' }}
                        >
                          ✕
                        </button>
                      </div>
                    ))}
                    <button
                      type="button"
                      onClick={() => addDialogueLine(idx, 'filipino')}
                      disabled={saving}
                      className="btn-secondary"
                      style={{ padding: '6px 12px', fontSize: 12 }}
                    >
                      + Add Filipino line
                    </button>
                  </div>
                  <div className="form-group full-width">
                    <label htmlFor={`scene-visual-prompt-${scene.order_index ?? idx}`}>
                      Visual Prompt
                    </label>
                    <textarea
                      id={`scene-visual-prompt-${scene.order_index ?? idx}`}
                      value={scene.visual_prompt ?? ''}
                      onChange={(e) =>
                        handleSceneFieldChange(idx, 'visual_prompt', e.target.value || null)
                      }
                      rows={2}
                      disabled={saving}
                      placeholder="Prompt for AI video/image generation"
                    />
                  </div>
                  <div className="form-group full-width">
                    <label htmlFor={`scene-audio-cues-${scene.order_index ?? idx}`}>
                      Audio Cues
                    </label>
                    <textarea
                      id={`scene-audio-cues-${scene.order_index ?? idx}`}
                      value={scene.audio_cues ?? ''}
                      onChange={(e) =>
                        handleSceneFieldChange(idx, 'audio_cues', e.target.value || null)
                      }
                      rows={2}
                      disabled={saving}
                      placeholder="Cues for voice/sound generation"
                    />
                  </div>
                  <div className="scene-meta">
                    <span>Scene #{scene.scene_number}</span>
                    <span>Duration: {scene.duration_seconds ?? '—'}s</span>
                    <span>Status: {scene.status}</span>
                  </div>
                  <div className="form-group" style={{ marginTop: 12 }}>
                    <label htmlFor={`scene-duration-${scene.order_index ?? idx}`}>
                      Duration (seconds)
                    </label>
                    <input
                      id={`scene-duration-${scene.order_index ?? idx}`}
                      type="number"
                      value={scene.duration_seconds ?? ''}
                      onChange={(e) =>
                        handleSceneFieldChange(
                          idx,
                          'duration_seconds',
                          e.target.value === '' ? null : Number(e.target.value)
                        )
                      }
                      min="0"
                      disabled={saving}
                    />
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="form-actions">
          <button type="button" className="btn-secondary" onClick={() => setView('form')} disabled={saving}>
            ← Back to Generator
          </button>
          <button
            type="button"
            className="btn-save"
            onClick={handleSave}
            disabled={saving}
          >
            {saving ? 'Saving...' : 'Save Story'}
          </button>
        </div>
      </div>
    </main>
  );
}
