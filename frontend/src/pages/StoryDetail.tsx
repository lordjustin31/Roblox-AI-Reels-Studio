/**
 * Story Detail page — Roblox AI Reels Studio
 *
 * Read-only view of a saved story and all of its scenes.
 * Fetched from the backend via GET /api/stories/{storyId}.
 */

import { useState, useEffect, useCallback } from 'react';
import type {
  StoryResponse,
  ApiErrorBody,
  AssetExtractionResponse,
  AssetProposal,
} from '@/types';
import { fetchStory, extractAssets, ApiError } from '@/api/client';
import './Story.css';

export function StoryDetail({ storyId }: { storyId: number }) {
  const [story, setStory] = useState<StoryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [extracting, setExtracting] = useState(false);
  const [extractError, setExtractError] = useState<string | null>(null);
  const [assets, setAssets] = useState<AssetExtractionResponse | null>(null);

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

  const handleExtractAssets = useCallback(async () => {
    setExtracting(true);
    setExtractError(null);
    try {
      const result = await extractAssets(storyId);
      setAssets(result);
    } catch (err) {
      setExtractError(
        err instanceof ApiError
          ? `Asset extraction failed: ${(err.body as ApiErrorBody)?.detail || err.status}`
          : 'Failed to extract assets'
      );
    } finally {
      setExtracting(false);
    }
  }, [storyId]);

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

  // Map scene database IDs to human-readable scene numbers so extracted
  // asset proposals display the same numbering used in the scene list.
  const sceneNumberById = new Map<number, number>(
    story.scenes.map((scene) => [scene.id, scene.scene_number])
  );
  return (
    <main className="page-container story-page">
      <div className="page-actions">
        <button className="btn-secondary" type="button" onClick={goBack}>
          &larr; Back to Story Generator
        </button>
        <button
          className="btn-generate"
          type="button"
          onClick={handleExtractAssets}
          disabled={extracting}
        >
          {extracting ? 'Extracting...' : assets ? 'Re-extract Assets' : 'Extract Assets'}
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

      {extractError && <div className="alert alert-error">{extractError}</div>}

      {assets && (
        <div className="section-card">
          <h2 className="section-title">Extracted Assets</h2>
          <p className="page-description">
            AI-proposed reusable characters and environments for this story.
            These are review proposals only — nothing has been saved yet.
          </p>
          {assets.characters.length === 0 && assets.environments.length === 0 ? (
            <div className="empty-state">
              <p>No assets were identified in this story.</p>
            </div>
          ) : (
            <>
              {assets.characters.length > 0 && (
                <div className="asset-group">
                  <h3 className="asset-group-title">Characters ({assets.characters.length})</h3>
                  <div className="asset-list">
                    {assets.characters.map((asset, i) => (
                      <AssetCard key={`char-${i}`} asset={asset} sceneNumberById={sceneNumberById} />
                    ))}
                  </div>
                </div>
              )}
              {assets.environments.length > 0 && (
                <div className="asset-group">
                  <h3 className="asset-group-title">Environments ({assets.environments.length})</h3>
                  <div className="asset-list">
                    {assets.environments.map((asset, i) => (
                      <AssetCard key={`env-${i}`} asset={asset} sceneNumberById={sceneNumberById} />
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}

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

// ---------------------------------------------------------------------------
// AssetCard — displays a single extracted character/environment proposal
// ---------------------------------------------------------------------------

function AssetCard({
  asset,
  sceneNumberById,
}: {
  asset: AssetProposal;
  sceneNumberById: Map<number, number>;
}) {
  // Resolve database scene IDs to human-readable scene numbers. IDs that do
  // not correspond to a loaded scene are dropped rather than shown raw.
  const sceneNumbers = asset.scene_ids
    .map((id) => sceneNumberById.get(id))
    .filter((n): n is number => n !== undefined);

  return (
    <div className="asset-card">
      <div className="asset-card-header">
        <span className="asset-card-name">{asset.name}</span>
        {asset.is_duplicate && (
          <span className="asset-badge asset-badge-duplicate" title="Matches an existing project asset">
            Duplicate
          </span>
        )}
      </div>
      {asset.description && (
        <p className="asset-card-description">{asset.description}</p>
      )}
      {asset.visual_description && (
        <p className="asset-card-visual">
          <strong>Visual:</strong> {asset.visual_description}
        </p>
      )}
      {sceneNumbers.length > 0 && (
        <p className="asset-card-scenes">
          Appears in scene{sceneNumbers.length !== 1 ? 's' : ''}:{' '}
          {sceneNumbers.join(', ')}
        </p>
      )}
      {asset.is_duplicate && asset.existing_asset_name && (
        <p className="asset-card-duplicate-note">
          Matches existing asset &ldquo;{asset.existing_asset_name}&rdquo;
          {asset.existing_asset_id ? ` (#${asset.existing_asset_id})` : ''}
        </p>
      )}
    </div>
  );
}
