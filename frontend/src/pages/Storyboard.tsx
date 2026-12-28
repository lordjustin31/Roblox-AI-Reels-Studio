import { useState, useEffect, useCallback, useRef, type ChangeEvent } from 'react';
import type {
  StoryResponse,
  SceneResponse,
  Character,
  Environment,
  SceneKeyframeResponse,

  ApiErrorBody,
} from '@/types';
import {
  fetchStories,
  fetchStory,
  updateScene,
  reorderScenes,
  fetchStoryCharacters,
   generateSceneKeyframe,

  fetchStoryEnvironments,
  fetchSceneKeyframes,
  uploadSceneKeyframe,
  setKeyframePrimary,
  deleteSceneKeyframe,
  keyframeFileUrl,
  ApiError,
} from '@/api/client';
import { SceneVideoManager } from '@/components/SceneVideoManager';
import './Story.css';

export function Storyboard() {
  const [stories, setStories] = useState<StoryResponse[]>([]);
  const [loadingStories, setLoadingStories] = useState(true);
  const [storiesError, setStoriesError] = useState<string | null>(null);

  const [selectedStoryId, setSelectedStoryId] = useState<number | null>(null);
  const [story, setStory] = useState<StoryResponse | null>(null);
  const [loadingStory, setLoadingStory] = useState(false);
  const [storyError, setStoryError] = useState<string | null>(null);

  const [savedCharacters, setSavedCharacters] = useState<Character[]>([]);
  const [savedEnvironments, setSavedEnvironments] = useState<Environment[]>([]);
  const [assetsError, setAssetsError] = useState<string | null>(null);

  const [sceneEdits, setSceneEdits] = useState<Record<number, SceneResponse>>({});
  const [savingSceneId, setSavingSceneId] = useState<number | null>(null);
  const [reordering, setReordering] = useState(false);

  // --- Scene keyframe state (Milestone 05F-2) ---
  const [sceneKeyframes, setSceneKeyframes] = useState<
    Record<number, SceneKeyframeResponse[]>
  >({});
   const [generatingKeyframe, setGeneratingKeyframe] = useState<
     Record<number, boolean>
   >({});

  const [loadingKeyframes, setLoadingKeyframes] = useState<
    Record<number, boolean>
  >({});
  const [uploadingKeyframe, setUploadingKeyframe] = useState<
    Record<number, boolean>
  >({});
  const [deletingKeyframe, setDeletingKeyframe] = useState<Set<number>>(
    new Set()
  );
  const [keyframeError, setKeyframeError] = useState<string | null>(null);
  const [keyframeSuccess, setKeyframeSuccess] = useState<string | null>(null);

  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const pendingStoriesLoad = useRef(0);

  const loadStoriesList = useCallback(async () => {
    const loadId = ++pendingStoriesLoad.current;
    setLoadingStories(true);
    setStoriesError(null);
    try {
      const data = await fetchStories(undefined, 0, 100);
      if (loadId === pendingStoriesLoad.current) {
        setStories(data.stories);
        if (data.stories.length > 0 && selectedStoryId === null) {
          setSelectedStoryId(data.stories[0].id);
        }
      }
    } catch (err) {
      if (loadId === pendingStoriesLoad.current) {
        setStoriesError(err instanceof ApiError ? 'Failed to load stories: ' + ((err.body as ApiErrorBody)?.detail || err.status) : 'Failed to load stories');
      }
    } finally {
      if (loadId === pendingStoriesLoad.current) {
        setLoadingStories(false);
      }
    }
  }, [selectedStoryId]);

  useEffect(() => {
    loadStoriesList();
  }, [loadStoriesList]);

  // ---------------------------------------------------------------------------
  // Scene Keyframe Management (Milestone 05F-2)
  // ---------------------------------------------------------------------------

  const loadSceneKeyframes = useCallback(async (sceneId: number) => {
    setLoadingKeyframes((prev) => ({ ...prev, [sceneId]: true }));
    setKeyframeError(null);
    try {
      const data = await fetchSceneKeyframes(sceneId);
      setSceneKeyframes((prev) => ({ ...prev, [sceneId]: data.keyframes }));
    } catch (err) {
      setKeyframeError(
        err instanceof ApiError
          ? 'Failed to load keyframes: ' + ((err.body as ApiErrorBody)?.detail || err.status)
          : 'Failed to load keyframes'
      );
    } finally {
      setLoadingKeyframes((prev) => ({ ...prev, [sceneId]: false }));
    }
  }, [setLoadingKeyframes, setKeyframeError, setSceneKeyframes]);

  const loadStoryDetails = useCallback(async (storyId: number) => {
    setLoadingStory(true);
    setStoryError(null);
    setAssetsError(null);
    setSuccessMessage(null);
    setErrorMessage(null);
    try {
      const data = await fetchStory(storyId);
      setStory(data);
      const initialEdits: Record<number, SceneResponse> = {};
      data.scenes.forEach((s) => { initialEdits[s.id] = { ...s }; });
      setSceneEdits(initialEdits);

      try {
        const [chars, envs] = await Promise.all([fetchStoryCharacters(storyId), fetchStoryEnvironments(storyId)]);
        setSavedCharacters(chars);
        setSavedEnvironments(envs);
      } catch (err) {
        setSavedCharacters([]);
        setSavedEnvironments([]);
        setAssetsError(err instanceof ApiError ? 'Failed to load assets: ' + ((err.body as ApiErrorBody)?.detail || err.status) : 'Failed to load story assets');
      }

      // Load keyframes for each scene.
      await Promise.all(
        data.scenes.map((s) => loadSceneKeyframes(s.id))
      );
    } catch (err) {
      setStoryError(err instanceof ApiError ? 'Failed to load story details: ' + ((err.body as ApiErrorBody)?.detail || err.status) : 'Failed to load story details');
      setStory(null);
    } finally {
      setLoadingStory(false);
    }
  }, [loadSceneKeyframes]);

  // ---------------------------------------------------------------------------
  // Scene Keyframe Management (Milestone 05F-2)
  // ---------------------------------------------------------------------------

  const handleUploadKeyframe = async (sceneId: number, file: File): Promise<void> => {
    setUploadingKeyframe((prev) => ({ ...prev, [sceneId]: true }));
    setKeyframeError(null);
    try {
      const created = await uploadSceneKeyframe(sceneId, file);
      setSceneKeyframes((prev) => ({
        ...prev,
        [sceneId]: [...(prev[sceneId] ?? []), created],
      }));
      setKeyframeSuccess('Keyframe v' + created.version + ' uploaded successfully.');
      setTimeout(() => setKeyframeSuccess(null), 4000);
    } catch (err) {
      setKeyframeError(
        err instanceof ApiError
          ? 'Upload failed: ' + ((err.body as ApiErrorBody)?.detail || err.status)
          : 'Upload failed'
      );
    } finally {
      setUploadingKeyframe((prev) => ({ ...prev, [sceneId]: false }));
    }
  };

  const handleGenerateKeyframe = async (sceneId: number): Promise<void> => {
    if (generatingKeyframe[sceneId]) return; // prevent duplicate requests
    setGeneratingKeyframe((prev) => ({ ...prev, [sceneId]: true }));
    setKeyframeError(null);
    try {
      const result = await generateSceneKeyframe(sceneId);
      setSceneKeyframes((prev) => ({
        ...prev,
        [sceneId]: [...(prev[sceneId] ?? []), result.keyframe],
      }));
      setKeyframeSuccess('Keyframe v' + result.keyframe.version + ' generated via ' + result.provider + '.');
      setTimeout(() => setKeyframeSuccess(null), 4000);
    } catch (err) {
      setKeyframeError(
        err instanceof ApiError
          ? 'Generate failed: ' + ((err.body as ApiErrorBody)?.detail || err.status)
          : 'Generate failed'
      );
    } finally {
      setGeneratingKeyframe((prev) => ({ ...prev, [sceneId]: false }));
    }
  };

  const handleSetPrimary = async (keyframeId: number, sceneId: number) => {
    setKeyframeError(null);
    try {
      await setKeyframePrimary(keyframeId);
      setSceneKeyframes((prev) => {
        const list = prev[sceneId] ?? [];
        return {
          ...prev,
          [sceneId]: list.map((kf) =>
            kf.id === keyframeId ? { ...kf, is_primary: true } : { ...kf, is_primary: false }
          ),
        };
      });
      setKeyframeSuccess('Primary keyframe set.');
      setTimeout(() => setKeyframeSuccess(null), 3000);
    } catch (err) {
      setKeyframeError(
        err instanceof ApiError
          ? 'Failed to set primary: ' + ((err.body as ApiErrorBody)?.detail || err.status)
          : 'Failed to set primary'
      );
    }
  };

  const handleDeleteKeyframe = async (keyframeId: number, sceneId: number) => {
    if (!window.confirm('Delete this keyframe and its image file?')) return;
    setDeletingKeyframe((prev) => new Set([...prev, keyframeId]));
    setKeyframeError(null);
    try {
      await deleteSceneKeyframe(keyframeId);
      setSceneKeyframes((prev) => {
        const list = prev[sceneId] ?? [];
        return {
          ...prev,
          [sceneId]: list.filter((kf) => kf.id !== keyframeId),
        };
      });
      setKeyframeSuccess('Keyframe deleted.');
      setTimeout(() => setKeyframeSuccess(null), 3000);
    } catch (err) {
      setKeyframeError(
        err instanceof ApiError
          ? 'Delete failed: ' + ((err.body as ApiErrorBody)?.detail || err.status)
          : 'Delete failed'
      );
    } finally {
      setDeletingKeyframe((prev) => {
        const next = new Set(prev);
        next.delete(keyframeId);
        return next;
      });
    }
  };

  // Load keyframes whenever story details change.
  useEffect(() => {
    if (story) {
      story.scenes.forEach((s) => {
        loadSceneKeyframes(s.id);
      });
    }
  }, [story, loadSceneKeyframes]);

  useEffect(() => {
    if (selectedStoryId !== null) {
      loadStoryDetails(selectedStoryId);
    } else {
      setStory(null);
      setSceneEdits({});
      setSavedCharacters([]);
      setSavedEnvironments([]);
      setAssetsError(null);
    }
  }, [selectedStoryId, loadStoryDetails]);

  const handleStoryChange = (e: ChangeEvent<HTMLSelectElement>) => {
    const val = e.target.value;
    setSelectedStoryId(val ? Number(val) : null);
  };

  const handleSceneFieldChange = (sceneId: number, field: keyof SceneResponse, value: unknown) => {
    setSceneEdits((prev) => {
      const current = prev[sceneId];
      if (!current) return prev;
      return { ...prev, [sceneId]: { ...current, [field]: value } };
    });
    setSuccessMessage(null);
  };

  const handleDialogueLineChange = (sceneId: number, lang: 'en' | 'fil', lineIndex: number, value: string) => {
    setSceneEdits((prev) => {
      const current = prev[sceneId];
      if (!current) return prev;
      const key = lang === 'en' ? 'dialogue_en' : 'dialogue_filipino';
      const lines = [...(current[key] ?? [])];
      lines[lineIndex] = value;
      return { ...prev, [sceneId]: { ...current, [key]: lines } };
    });
    setSuccessMessage(null);
  };

  const addDialogueLine = (sceneId: number, lang: 'en' | 'fil') => {
    setSceneEdits((prev) => {
      const current = prev[sceneId];
      if (!current) return prev;
      const key = lang === 'en' ? 'dialogue_en' : 'dialogue_filipino';
      const lines = [...(current[key] ?? []), ''];
      return { ...prev, [sceneId]: { ...current, [key]: lines } };
    });
  };

  const removeDialogueLine = (sceneId: number, lang: 'en' | 'fil', lineIndex: number) => {
    setSceneEdits((prev) => {
      const current = prev[sceneId];
      if (!current) return prev;
      const key = lang === 'en' ? 'dialogue_en' : 'dialogue_filipino';
      const lines = (current[key] ?? []).filter((_, i) => i !== lineIndex);
      return { ...prev, [sceneId]: { ...current, [key]: lines.length === 0 ? null : lines } };
    });
  };

  const handleSaveScene = async (sceneId: number) => {
    const edited = sceneEdits[sceneId];
    if (!edited) return;
    setSavingSceneId(sceneId);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const updated = await updateScene(sceneId, {
        title: edited.title.trim(),
        description: edited.description?.trim() || null,
        dialogue_en: edited.dialogue_en ?? null,
        dialogue_filipino: edited.dialogue_filipino ?? null,
        duration_seconds: edited.duration_seconds ?? null,
        visual_prompt: edited.visual_prompt?.trim() || null,
        audio_cues: edited.audio_cues?.trim() || null,
        status: edited.status,
      });

      if (story) {
        const nextScenes = story.scenes.map((s) => (s.id === sceneId ? updated : s));
        setStory({ ...story, scenes: nextScenes });
      }
      setSceneEdits((prev) => ({ ...prev, [sceneId]: { ...updated } }));
      setSuccessMessage('Scene #' + updated.scene_number + ' saved successfully.');
    } catch (err) {
      setErrorMessage(err instanceof ApiError ? 'Failed to save scene: ' + ((err.body as ApiErrorBody)?.detail || err.status) : 'Failed to save scene');
    } finally {
      setSavingSceneId(null);
    }
  };

  const handleMoveScene = async (index: number, direction: 'up' | 'down') => {
    if (!story) return;
    const scenes = [...story.scenes].sort((a, b) => a.order_index - b.order_index);
    const targetIndex = direction === 'up' ? index - 1 : index + 1;
    if (targetIndex < 0 || targetIndex >= scenes.length) return;

    const temp = scenes[index];
    scenes[index] = scenes[targetIndex];
    scenes[targetIndex] = temp;

    const sceneIds = scenes.map((s) => s.id);
    setReordering(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const reordered = await reorderScenes({ story_id: story.id, scene_ids: sceneIds });
      const sorted = [...reordered].sort((a, b) => a.order_index - b.order_index);
      setStory({ ...story, scenes: sorted });
      const newEdits: Record<number, SceneResponse> = {};
      sorted.forEach((s) => { newEdits[s.id] = { ...s }; });
      setSceneEdits(newEdits);
      setSuccessMessage('Scenes reordered successfully.');
    } catch (err) {
      setErrorMessage(err instanceof ApiError ? 'Failed to reorder scenes: ' + ((err.body as ApiErrorBody)?.detail || err.status) : 'Failed to reorder scenes');
    } finally {
      setReordering(false);
    }
  };

  const sortedScenes = story ? [...story.scenes].sort((a, b) => a.order_index - b.order_index) : [];
  const totalDuration = sortedScenes.reduce((sum, s) => sum + (s.duration_seconds ?? 0), 0);

  return (
    <main className="page-container story-page">
      <header className="story-header">
        <h1 className="page-title">Storyboard Planning</h1>
        <p className="page-description">Plan scene shots, dialogue, visual prompts, and reorder sequences for your Roblox reels.</p>
      </header>

      {storiesError && <div className="alert alert-error">{storiesError}</div>}
      {errorMessage && <div className="alert alert-error">{errorMessage}</div>}
      {successMessage && <div className="alert alert-success">{successMessage}</div>}

      <div className="section-card" style={{ marginBottom: 24 }}>
        <div className="form-group">
          <label htmlFor="story-selector">Select Story</label>
          <select id="story-selector" value={selectedStoryId ?? ''} onChange={handleStoryChange} disabled={loadingStories}>
            {stories.length === 0 ? <option value="">No stories available. Create a story first.</option> : <option value="">Select a story...</option>}
            {stories.map((s) => (
              <option key={s.id} value={s.id}>{s.title} (Project #{s.project_id} &middot; {s.scenes.length} scenes)</option>
            ))}
          </select>
          <p className="form-hint">Choose a saved story to view and edit its storyboard scenes.</p>
        </div>
      </div>

      {loadingStories && <div className="empty-state"><p>Loading stories...</p></div>}

      {!loadingStories && stories.length === 0 && (
        <div className="section-card empty-state">
          <p>No saved stories found. Generate or save a story first to use the storyboard.</p>
          <div style={{ marginTop: 16 }}>
            <button type="button" className="btn-secondary" onClick={() => { window.location.hash = '#/story'; }}>Go to Story Generator</button>
          </div>
        </div>
      )}

      {selectedStoryId !== null && loadingStory && (
        <div className="empty-state"><div className="spinner" role="status" aria-label="Loading storyboard" /><p>Loading storyboard scenes...</p></div>
      )}

      {selectedStoryId !== null && storyError && <div className="alert alert-error">{storyError}</div>}

      {story && !loadingStory && (
        <>
          <div className="section-card" style={{ marginBottom: 24 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 16 }}>
              <div>
                <h2 className="section-title" style={{ marginBottom: 8 }}>{story.title}</h2>
                <p className="page-description" style={{ margin: 0 }}>
                  Project #{story.project_id} &middot; Language: {story.language.toUpperCase()} &middot; Status: {story.status} &middot; Total Duration: {totalDuration}s ({story.scenes.length} scenes)
                </p>
                {story.hook && <p style={{ margin: '8px 0 0', fontSize: 13, color: '#b0b0b8' }}><strong>Hook:</strong> {story.hook}</p>}
                {story.theme && <p style={{ margin: '4px 0 0', fontSize: 13, color: '#b0b0b8' }}><strong>Theme:</strong> {story.theme}</p>}
              </div>
              <div>
                <button type="button" className="btn-secondary" onClick={() => { window.location.hash = '#/stories/' + story.id; }}>View Story Details &amp; Assets</button>
              </div>
            </div>

            <div style={{ marginTop: 20, paddingTop: 16, borderTop: '1px solid #2a2a36' }}>
              <h4 style={{ fontSize: 13, fontWeight: 700, color: '#9494a0', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 10 }}>Project Assets Context</h4>
              {assetsError && <div className="alert alert-error" style={{ marginBottom: 12, padding: '8px 12px', fontSize: 13 }}>{assetsError}</div>}

              <div style={{ marginBottom: 12 }}>
                <span style={{ fontSize: 12, fontWeight: 600, color: '#a1a1aa', display: 'block', marginBottom: 6 }}>Characters</span>
                {savedCharacters.length === 0 ? (
                  <p style={{ fontSize: 13, color: '#71717a', fontStyle: 'italic', margin: 0 }}>No characters linked to this story yet.</p>
                ) : (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                    {savedCharacters.map((c) => (
                      <span key={'char-' + c.id} style={{ background: 'rgba(192, 132, 252, 0.1)', border: '1px solid rgba(192, 132, 252, 0.3)', color: '#d8b4fe', padding: '4px 10px', borderRadius: 6, fontSize: 12, fontWeight: 600 }} title={c.description || c.name}>
                        Character: {c.name}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div>
                <span style={{ fontSize: 12, fontWeight: 600, color: '#a1a1aa', display: 'block', marginBottom: 6 }}>Environments</span>
                {savedEnvironments.length === 0 ? (
                  <p style={{ fontSize: 13, color: '#71717a', fontStyle: 'italic', margin: 0 }}>No environments linked to this story yet.</p>
                ) : (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                    {savedEnvironments.map((e) => (
                      <span key={'env-' + e.id} style={{ background: 'rgba(79, 140, 255, 0.1)', border: '1px solid rgba(79, 140, 255, 0.3)', color: '#93c5fd', padding: '4px 10px', borderRadius: 6, fontSize: 12, fontWeight: 600 }} title={e.description || e.name}>
                        Environment: {e.name}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>

          <div className="section-card">
            <h2 className="section-title">Story Scenes ({sortedScenes.length})</h2>
            {sortedScenes.length === 0 ? (
              <div className="empty-state"><p>This story has no scenes.</p></div>
            ) : (
              <div className="scene-list">
                {sortedScenes.map((scene, idx) => {
                  const edited = sceneEdits[scene.id] || scene;
                  const isSaving = savingSceneId === scene.id;

                  return (
                    <div key={scene.id} className="scene-card">
                      <div className="scene-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                          <span className="scene-number">#{scene.scene_number}</span>
                          <span className="scene-title-text">{edited.title || 'Scene ' + scene.scene_number}</span>
                        </div>
                        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }} onClick={(e) => e.stopPropagation()}>
                          <button type="button" className="btn-secondary" style={{ padding: '4px 8px', fontSize: 12 }} disabled={idx === 0 || reordering} onClick={() => handleMoveScene(idx, 'up')} title="Move Up">&uarr; Up</button>
                          <button type="button" className="btn-secondary" style={{ padding: '4px 8px', fontSize: 12 }} disabled={idx === sortedScenes.length - 1 || reordering} onClick={() => handleMoveScene(idx, 'down')} title="Move Down">&darr; Down</button>
                        </div>
                      </div>

                      <div className="scene-body">
                        <div className="scene-fields">
                          <div className="form-group full-width">
                            <label htmlFor={'sb-title-' + scene.id}>Scene Title</label>
                            <input id={'sb-title-' + scene.id} type="text" value={edited.title} onChange={(e) => handleSceneFieldChange(scene.id, 'title', e.target.value)} disabled={isSaving} />
                          </div>

                          <div className="form-group full-width">
                            <label htmlFor={'sb-desc-' + scene.id}>Description</label>
                            <textarea id={'sb-desc-' + scene.id} value={edited.description ?? ''} onChange={(e) => handleSceneFieldChange(scene.id, 'description', e.target.value)} rows={2} disabled={isSaving} placeholder="Scene summary/action" />
                          </div>

                          <div className="form-group full-width">
                            <label>English Dialogue Lines</label>
                            {(edited.dialogue_en ?? []).map((line, li) => (
                              <div key={li} style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}>
                                <input type="text" value={line} onChange={(e) => handleDialogueLineChange(scene.id, 'en', li, e.target.value)} disabled={isSaving} placeholder="English line" style={{ flex: 1 }} />
                                <button type="button" onClick={() => removeDialogueLine(scene.id, 'en', li)} disabled={isSaving} className="icon-btn" title="Remove line" style={{ padding: 4, color: '#ef4444', background: 'transparent', border: 'none', cursor: 'pointer' }}>&#10005;</button>
                              </div>
                            ))}
                            <button type="button" onClick={() => addDialogueLine(scene.id, 'en')} disabled={isSaving} className="btn-secondary" style={{ padding: '6px 12px', fontSize: 12, marginTop: 4 }}>+ Add English Line</button>
                          </div>

                          <div className="form-group full-width">
                            <label>Filipino Dialogue Lines</label>
                            {(edited.dialogue_filipino ?? []).map((line, li) => (
                              <div key={li} style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}>
                                <input type="text" value={line} onChange={(e) => handleDialogueLineChange(scene.id, 'fil', li, e.target.value)} disabled={isSaving} placeholder="Filipino line" style={{ flex: 1 }} />
                                <button type="button" onClick={() => removeDialogueLine(scene.id, 'fil', li)} disabled={isSaving} className="icon-btn" title="Remove line" style={{ padding: 4, color: '#ef4444', background: 'transparent', border: 'none', cursor: 'pointer' }}>&#10005;</button>
                              </div>
                            ))}
                            <button type="button" onClick={() => addDialogueLine(scene.id, 'fil')} disabled={isSaving} className="btn-secondary" style={{ padding: '6px 12px', fontSize: 12, marginTop: 4 }}>+ Add Filipino Line</button>
                          </div>

                          <div className="form-group full-width">
                            <label htmlFor={'sb-visual-' + scene.id}>Visual Prompt</label>
                            <textarea id={'sb-visual-' + scene.id} value={edited.visual_prompt ?? ''} onChange={(e) => handleSceneFieldChange(scene.id, 'visual_prompt', e.target.value)} rows={2} disabled={isSaving} placeholder="Prompt for AI video/image generation" />
                          </div>

                          <div className="form-group full-width">
                            <label htmlFor={'sb-audio-' + scene.id}>Audio Cues</label>
                            <textarea id={'sb-audio-' + scene.id} value={edited.audio_cues ?? ''} onChange={(e) => handleSceneFieldChange(scene.id, 'audio_cues', e.target.value)} rows={2} disabled={isSaving} placeholder="Sound effects / background music cues" />
                          </div>

                          <div className="form-group">
                            <label htmlFor={'sb-duration-' + scene.id}>Duration (seconds)</label>
                            <input id={'sb-duration-' + scene.id} type="number" value={edited.duration_seconds ?? ''} onChange={(e) => handleSceneFieldChange(scene.id, 'duration_seconds', e.target.value === '' ? null : Number(e.target.value))} min="0" disabled={isSaving} />
                          </div>

                          <div className="form-group">
                            <label htmlFor={'sb-status-' + scene.id}>Status</label>
                            <select id={'sb-status-' + scene.id} value={edited.status} onChange={(e) => handleSceneFieldChange(scene.id, 'status', e.target.value)} disabled={isSaving}>
                              <option value="pending">Pending</option>
                              <option value="completed">Completed</option>
                            </select>
                          </div>
                          <div style={{ marginTop: 20, paddingTop: 16, borderTop: '1px solid #2a2a36' }}>
                            <h4 style={{ fontSize: 13, fontWeight: 700, color: '#9494a0', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 10 }}>Keyframes</h4>
                            {loadingKeyframes[scene.id] && (
                              <div className="empty-state" style={{ padding: 24 }}>
                                <div className="spinner" role="status" aria-label="Loading keyframes" />
                                <p style={{ margin: 8 }}>Loading keyframes...</p>
                              </div>
                            )}
                            {keyframeError && <div className="alert alert-error" style={{ marginBottom: 12 }}>{keyframeError}</div>}
                            {keyframeSuccess && <div className="alert alert-success" style={{ marginBottom: 12 }}>{keyframeSuccess}</div>}
                            {sceneKeyframes[scene.id] && (
                              <>
                                {sceneKeyframes[scene.id].length === 0 ? (
                                  <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', padding: 32, gap: 12, color: '#71717a' }}>
                                    <span style={{ fontSize: 14 }}>No keyframes yet</span>
                                    <p style={{ fontSize: 12, margin: 0 }}>Upload an image to set a reference frame for this scene.</p>
                                    <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer', fontSize: 13, color: '#c084fc', marginTop: 12 }}>
                                      <input type="file" accept="image/*" style={{ display: 'none' }} onChange={(e) => { if (e.target.files?.[0]) handleUploadKeyframe(scene.id, e.target.files[0]); }} />
                                      <span>Upload keyframe</span>
                                    </label>
                                  </div>
                                ) : (
                                  <>
                                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(180px, 1fr))', gap: 12, marginBottom: 12 }}>
                                      {sceneKeyframes[scene.id].map((kf) => (
                                        <div key={kf.id} className="asset-card" style={{ position: 'relative', padding: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
                                          <img src={keyframeFileUrl(kf.id)} alt={`Keyframe v${kf.version}`} style={{ width: '100%', height: 120, objectFit: 'cover', borderRadius: 6, background: '#1e1e26' }} />
                                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 11 }}>
                                            <span style={{ color: '#e8e8ea', fontWeight: 600 }}>v{kf.version}</span>
                                            {kf.is_primary ? <span style={{ background: 'rgba(34, 197, 94, 0.15)', color: '#22c55e', border: '1px solid rgba(34, 197, 94, 0.4)', padding: '2px 6px', borderRadius: 4, fontWeight: 700 }}>Primary</span> : null}
                                          </div>
                                          <div style={{ display: 'flex', gap: 6 }}>
                                            <button type="button" disabled={uploadingKeyframe[scene.id]} onClick={() => handleSetPrimary(kf.id, scene.id)} className="btn-secondary" style={{ flex: 1, padding: '4px 8px', fontSize: 11 }}>
                                              {kf.is_primary ? 'Primary' : 'Set Primary'}
                                            </button>
                                            <button type="button" disabled={deletingKeyframe.has(kf.id)} onClick={() => handleDeleteKeyframe(kf.id, scene.id)} style={{ padding: '4px 8px', fontSize: 11, color: '#ef4444', background: 'transparent', border: '1px solid #ef4444', borderRadius: 4, cursor: 'pointer' }}>
                                              Delete
                                            </button>
                                          </div>
                                        </div>
                                      ))}
                                    </div>
                                    <div style={{ marginTop: 12, display: 'flex', gap: 12, alignItems: 'center' }}>
                                      <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer', fontSize: 13, color: '#c084fc', marginTop: 8 }}>
                                        <input type="file" accept="image/*" style={{ display: 'none' }} onChange={(e) => { if (e.target.files?.[0]) handleUploadKeyframe(scene.id, e.target.files[0]); }} />
                                        <span>+ Add Keyframe</span>
                                      </label>
                                      <button
                                        type="button"
                                        disabled={generatingKeyframe[scene.id]}
                                        onClick={() => handleGenerateKeyframe(scene.id)}
                                        style={{ fontSize: 13, color: '#c084fc', background: 'transparent', border: '1px solid #c084fc', borderRadius: 4, padding: '6px 12px', cursor: generatingKeyframe[scene.id] ? 'not-allowed' : 'pointer', marginTop: 8 }}
                                      >
                                        {generatingKeyframe[scene.id] ? 'Generating...' : 'Generate Keyframe'}
                                      </button>
                                    </div>
                                    {uploadingKeyframe[scene.id] && (
                                      <div className="empty-state" style={{ padding: 16 }}>
                                        <div className="spinner" role="status" aria-label="Uploading keyframe" />
                                        <p style={{ margin: 8 }}>Uploading...</p>
                                      </div>
                                    )}
                                  </>
                                )}
                              </>
                            )}
                            </div>
                            <SceneVideoManager sceneId={scene.id} />
                        </div>

                        <div style={{ marginTop: 16, display: 'flex', justifyContent: 'flex-end' }}>
                          <button type="button" className="btn-save" onClick={() => handleSaveScene(scene.id)} disabled={isSaving} style={{ padding: '8px 16px', fontSize: 14 }}>
                            {isSaving ? 'Saving...' : 'Save Scene'}
                          </button>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </>
      )}
    </main>
  );
}
