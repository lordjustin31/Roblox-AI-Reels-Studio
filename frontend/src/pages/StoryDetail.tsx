/**
 * Story Detail page — Roblox AI Reels Studio
 *
 * Read-only view of a saved story and all of its scenes.
 * Fetched from the backend via GET /api/stories/{storyId}.
 */

import { useState, useEffect, useCallback } from 'react';
import type { StoryResponse, ApiErrorBody } from '@/types';
import { fetchStory, ApiError } from '@/api/client';

export function StoryDetail({ storyId }: { storyId: number }) {
  const [story, setStory] = useState<StoryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadStory = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchStory(storyId);
      setStory(data);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `Failed to load story: ${(err.body as ApiErrorBody)?.detail || err.status}`
          : 'Failed to load story'
      );
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  useEffect(() => {
    loadStory();
  }, [loadStory]);

  const goBack = useCallback(() => {
    window.location.hash = '/story';
  }, []);

  // Loading state.
  if (loading) {
    return (
      <main className="page-container story-page">
        <div className="page-actions">
          <button className="btn-secondary" type="button" onClick={goBack}>
            &larr; Back to Story Generator
          </button>
        </div>
        <div className="empty-state">
          <div className="spinner" role="status" aria-label="Loading story" />
          <p>Loading story...</p>
        </div>
      </main>
    );
  }

  // Error state.
  if (error) {
    return (
      <main className="page-container story-page">
        <div className="page-actions">
          <button className="btn-secondary" type="button" onClick={goBack}>
            &larr; Back to Story Generator
          </button>
        </div>
        <div className="alert alert-error">{error}</div>
      </main>
    );
  }

  // No story (should not happen when not loading and no error).
  if (!story) {
    return null;
  }

  const totalDuration = story.scenes.reduce(
    (sum, scene) => sum + (scene.duration_seconds ?? 0),
    0
  );
  return (
    <main className="page-container story-page">
      <div className="page-actions">
        <button className="btn-secondary" type="button" onClick={goBack}>
          &larr; Back to Story Generator
        </button>
      </div>
      <header className="story-header">
        <h1 className="page-title">{story.title}</h1>
        <p className="page-description">
          Saved story &middot; Project #{story.project_id} &middot;{' '}
          {story.scenes.length} scene{story.scenes.length !== 1 ? 's' : ''}
          {totalDuration > 0 && ` &middot; ~${totalDuration}s`}
        </p>
      </header>

      <div className="project-detail">
        <div className="detail-row">
          <span className="detail-label">Story ID</span>
          <span className="detail-value">#{story.id}</span>
        </div>
        <div className="detail-row">
          <span className="detail-label">Project</span>
          <span className="detail-value">#{story.project_id}</span>
        </div>
        <div className="detail-row">
          <span className="detail-label">Language</span>
          <span className="detail-value">{story.language}</span>
        </div>
        <div className="detail-row">
          <span className="detail-label">Status</span>
          <span className="detail-value">{story.status}</span>
        </div>
        <div className="detail-row">
          <span className="detail-label">Estimated Duration</span>
          <span className="detail-value">
            {story.estimated_duration_seconds}s
          </span>
        </div>
        {story.hook && (
          <div className="detail-row">
            <span className="detail-label">Hook</span>
            <span className="detail-value">{story.hook}</span>
          </div>
        )}
        {story.theme && (
          <div className="detail-row">
            <span className="detail-label">Theme</span>
            <span className="detail-value">{story.theme}</span>
          </div>
        )}
        <div className="detail-row">
          <span className="detail-label">Created</span>
          <span className="detail-value">{story.created_at}</span>
        </div>
        <div className="detail-row">
          <span className="detail-label">Updated</span>
          <span className="detail-value">{story.updated_at}</span>
        </div>
      </div>

      <div className="section-card">
        <h2 className="section-title">Scenes ({story.scenes.length})</h2>
        <div className="scene-list">
          {story.scenes.map((scene) => (
            <div key={scene.id} className="scene-card">
              <div className="scene-header">
                <span className="scene-number">{scene.scene_number}</span>
                <span className="scene-title-text">{scene.title}</span>
              </div>
              <div className="scene-body">
                {scene.description && (
                  <div className="form-group full-width">
                    <label>Description</label>
                    <p>{scene.description}</p>
                  </div>
                )}
                <div className="scene-fields">
                  <div className="form-group">
                    <label>English Dialogue</label>
                    {(scene.dialogue_en ?? []).map((line, i) => (
                      <div key={i} className="dialogue-line">{line}</div>
                    ))}
                    {scene.dialogue_en?.length === 0 && (
                      <span className="dialogue-line">—</span>
                    )}
                  </div>
                  <div className="form-group">
                    <label>Filipino Dialogue</label>
                    {(scene.dialogue_filipino ?? []).map((line, i) => (
                      <div key={i} className="dialogue-line">{line}</div>
                    ))}
                    {scene.dialogue_filipino?.length === 0 && (
                      <span className="dialogue-line">—</span>
                    )}
                  </div>
                  <div className="form-group full-width">
                    <label>Visual Prompt</label>
                    <p className="dialogue-line">
                      {scene.visual_prompt ?? '—'}
                    </p>
                  </div>
                  <div className="form-group full-width">
                    <label>Audio Cues</label>
                    <p className="dialogue-line">
                      {scene.audio_cues ?? '—'}
                    </p>
                  </div>
                </div>
                <div className="scene-meta">
                  <span>
                    Duration: {scene.duration_seconds ?? '—'}s
                  </span>
                  <span>Status: {scene.status}</span>
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </main>
  );
}
