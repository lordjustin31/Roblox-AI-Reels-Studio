/**
 * Story Detail page â€” Roblox AI Reels Studio
 *
 * Read-only view of a saved story and all of its scenes.
 * Fetched from the backend via GET /api/stories/{storyId}.
 */

import { useState, useEffect, useCallback, useMemo } from 'react';
import type {
  StoryResponse,
  ApiErrorBody,
  AssetExtractionResponse,
  AssetProposal,
  Character,
  Environment,
  AssetApprovalRequest,
} from '@/types';
import {
  fetchStory,
  extractAssets,
  fetchStoryCharacters,
  fetchStoryEnvironments,
  approveStoryAssets,
  ApiError,
} from '@/api/client';
import './Story.css';

// Editable copy of an extracted proposal. `key` is a stable client-side
// identifier (not sent to the backend); `selected` drives approval.
interface EditableProposal {
  key: string;
  name: string;
  description: string;
  visual_description: string;
  selected: boolean;
  is_duplicate: boolean;
  existing_asset_name: string | null;
  existing_asset_id: number | null;
  scene_ids: number[];
}

function toEditable(asset: AssetProposal, prefix: string, index: number): EditableProposal {
  return {
    key: `${prefix}-${index}`,
    name: asset.name,
    description: asset.description ?? '',
    visual_description: asset.visual_description ?? '',
    selected: !asset.is_duplicate, // default: approve non-duplicates
    is_duplicate: asset.is_duplicate,
    existing_asset_name: asset.existing_asset_name ?? null,
    existing_asset_id: asset.existing_asset_id ?? null,
    scene_ids: asset.scene_ids,
  };
}

export function StoryDetail({ storyId }: { storyId: number }) {
  const [story, setStory] = useState<StoryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [extracting, setExtracting] = useState(false);
  const [extractError, setExtractError] = useState<string | null>(null);
  const [assets, setAssets] = useState<AssetExtractionResponse | null>(null);

  // Editable proposals derived from the latest extraction result.
  const [charProposals, setCharProposals] = useState<EditableProposal[]>([]);
  const [envProposals, setEnvProposals] = useState<EditableProposal[]>([]);

  // Saved storyâ€“asset associations (display-only).
  const [savedCharacters, setSavedCharacters] = useState<Character[]>([]);
  const [savedEnvironments, setSavedEnvironments] = useState<Environment[]>([]);

  // Approval submission state.
  const [approving, setApproving] = useState(false);
  const [approveError, setApproveError] = useState<string | null>(null);
  const [approveSuccess, setApproveSuccess] = useState<string | null>(null);
  const [showPreview, setShowPreview] = useState(false);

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

  const loadAssociations = useCallback(async () => {
    try {
      const [chars, envs] = await Promise.all([
        fetchStoryCharacters(storyId),
        fetchStoryEnvironments(storyId),
      ]);
      setSavedCharacters(chars);
      setSavedEnvironments(envs);
    } catch {
      // Associations are best-effort; don't block the page if they fail.
    }
  }, [storyId]);

  useEffect(() => {
    loadStory();
    loadAssociations();
  }, [loadStory, loadAssociations]);

  const goBack = useCallback(() => {
    window.location.hash = '/story';
  }, []);

  const handleExtractAssets = useCallback(async () => {
    setExtracting(true);
    setExtractError(null);
    try {
      const result = await extractAssets(storyId);
      setAssets(result);
      setCharProposals(result.characters.map((a, i) => toEditable(a, 'char', i)));
      setEnvProposals(result.environments.map((a, i) => toEditable(a, 'env', i)));
      setApproveError(null);
      setApproveSuccess(null);
      setShowPreview(false);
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

  // --- Proposal editing / selection -----------------------------------------

  const updateProposal = useCallback(
    (
      kind: 'char' | 'env',
      key: string,
      field: 'name' | 'description' | 'visual_description' | 'selected',
      value: string | boolean
    ) => {
      const setter = kind === 'char' ? setCharProposals : setEnvProposals;
      setter((prev) =>
        prev.map((p) => (p.key === key ? { ...p, [field]: value } : p))
      );
      setApproveSuccess(null);
    },
    []
  );

  const selectedChars = useMemo(
    () => charProposals.filter((p) => p.selected),
    [charProposals]
  );
  const selectedEnvs = useMemo(
    () => envProposals.filter((p) => p.selected),
    [envProposals]
  );

  // Validation: every selected proposal must have a non-empty trimmed name.
  const invalidSelected = useMemo(() => {
    const bad = (p: EditableProposal) => p.selected && p.name.trim().length === 0;
    return [...charProposals, ...envProposals].some(bad);
  }, [charProposals, envProposals]);

  const canSubmit =
    (selectedChars.length + selectedEnvs.length) > 0 && !invalidSelected && !approving;

  const handleApprove = useCallback(async () => {
    if (!canSubmit) return;
    setApproving(true);
    setApproveError(null);
    setApproveSuccess(null);
    try {
      const payload: AssetApprovalRequest = {
        characters: selectedChars.map((p) => ({
          name: p.name.trim(),
          description: p.description.trim() || null,
          visual_description: p.visual_description.trim() || null,
        })),
        environments: selectedEnvs.map((p) => ({
          name: p.name.trim(),
          description: p.description.trim() || null,
          visual_description: p.visual_description.trim() || null,
        })),
      };
      const result = await approveStoryAssets(storyId, payload);
      const created = result.created_count;
      const reused = result.reused_count;
      setApproveSuccess(
        `Approved ${created + reused} asset${created + reused !== 1 ? 's' : ''} ` +
          `(${created} created, ${reused} reused).`
      );
      // Clear proposals and refresh saved associations.
      setAssets(null);
      setCharProposals([]);
      setEnvProposals([]);
      setShowPreview(false);
      await loadAssociations();
    } catch (err) {
      if (err instanceof ApiError) {
        const body = err.body as { detail?: unknown } | undefined;
        const detail = body?.detail;
        let msg: string;
        if (typeof detail === 'string') {
          msg = detail;
        } else if (Array.isArray(detail)) {
          msg = detail
            .map((d) => {
              if (typeof d === 'object' && d !== null && 'msg' in d) {
                return String((d as { msg: unknown }).msg);
              }
              return JSON.stringify(d);
            })
            .join('; ');
        } else {
          msg = `HTTP ${err.status}`;
        }
        setApproveError(`Approval failed (${err.status}): ${msg}`);
      } else {
        setApproveError('Approval failed: unexpected error');
      }
    } finally {
      setApproving(false);
    }
  }, [canSubmit, selectedChars, selectedEnvs, storyId, loadAssociations]);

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
            These are review proposals only â€” nothing has been saved yet.
          </p>
          {assets.characters.length === 0 && assets.environments.length === 0 ? (
            <div className="empty-state">
              <p>No assets were identified in this story.</p>
            </div>
          ) : (
            <>
              {charProposals.length > 0 && (
                <div className="asset-group">
                  <h3 className="asset-group-title">Characters ({charProposals.length})</h3>
                  <div className="asset-list">
                    {charProposals.map((p) => (
                      <ProposalCard
                        key={p.key}
                        proposal={p}
                        kind="char"
                        sceneNumberById={sceneNumberById}
                        onUpdate={updateProposal}
                      />
                    ))}
                  </div>
                </div>
              )}
              {envProposals.length > 0 && (
                <div className="asset-group">
                  <h3 className="asset-group-title">Environments ({envProposals.length})</h3>
                  <div className="asset-list">
                    {envProposals.map((p) => (
                      <ProposalCard
                        key={p.key}
                        proposal={p}
                        kind="env"
                        sceneNumberById={sceneNumberById}
                        onUpdate={updateProposal}
                      />
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
          <ApprovalFooter
            selectedChars={selectedChars}
            selectedEnvs={selectedEnvs}
            invalidSelected={invalidSelected}
            canSubmit={canSubmit}
            approving={approving}
            showPreview={showPreview}
            onTogglePreview={() => setShowPreview((v) => !v)}
            onApprove={handleApprove}
            error={approveError}
          />
        </div>
      )}

      {approveSuccess && <div className="alert alert-success">{approveSuccess}</div>}

      {(savedCharacters.length > 0 || savedEnvironments.length > 0) && (
        <div className="section-card">
          <h2 className="section-title">Story Assets</h2>
          {savedCharacters.length > 0 && (
            <div className="asset-group">
              <h3 className="asset-group-title">Characters ({savedCharacters.length})</h3>
              <div className="asset-list">
                {savedCharacters.map((c) => (
                  <SavedAssetCard key={c.id} asset={c} type="character" />
                ))}
              </div>
            </div>
          )}
          {savedEnvironments.length > 0 && (
            <div className="asset-group">
              <h3 className="asset-group-title">Environments ({savedEnvironments.length})</h3>
              <div className="asset-list">
                {savedEnvironments.map((e) => (
                  <SavedAssetCard key={e.id} asset={e} type="environment" />
                ))}
              </div>
            </div>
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
                      <span className="dialogue-line">â€”</span>
                    )}
                  </div>
                  <div className="form-group">
                    <label>Filipino Dialogue</label>
                    {(scene.dialogue_filipino ?? []).map((line, i) => (
                      <div key={i} className="dialogue-line">{line}</div>
                    ))}
                    {scene.dialogue_filipino?.length === 0 && (
                      <span className="dialogue-line">â€”</span>
                    )}
                  </div>
                  <div className="form-group full-width">
                    <label>Visual Prompt</label>
                    <p className="dialogue-line">
                      {scene.visual_prompt ?? 'â€”'}
                    </p>
                  </div>
                  <div className="form-group full-width">
                    <label>Audio Cues</label>
                    <p className="dialogue-line">
                      {scene.audio_cues ?? 'â€”'}
                    </p>
                  </div>
                </div>
                <div className="scene-meta">
                  <span>
                    Duration: {scene.duration_seconds ?? 'â€”'}s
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
// ProposalCard — editable/selectable extracted asset proposal
// ---------------------------------------------------------------------------

function ProposalCard({
  proposal,
  kind,
  sceneNumberById,
  onUpdate,
}: {
  proposal: EditableProposal;
  kind: 'char' | 'env';
  sceneNumberById: Map<number, number>;
  onUpdate: (
    kind: 'char' | 'env',
    key: string,
    field: 'name' | 'description' | 'visual_description' | 'selected',
    value: string | boolean
  ) => void;
}) {
  const sceneNumbers = proposal.scene_ids
    .map((id) => sceneNumberById.get(id))
    .filter((n): n is number => n !== undefined);
  const nameEmpty = proposal.selected && proposal.name.trim().length === 0;

  return (
    <div className={`asset-card${proposal.selected ? ' asset-card-selected' : ''}`}>
      <div className="asset-card-header">
        <label className="asset-select">
          <input
            type="checkbox"
            checked={proposal.selected}
            onChange={(e) => onUpdate(kind, proposal.key, 'selected', e.target.checked)}
          />
          <span>Approve</span>
        </label>
        {proposal.is_duplicate && (
          <span className="asset-badge asset-badge-duplicate" title="Matches an existing project asset">
            Duplicate
          </span>
        )}
      </div>
      <div className="form-group full-width">
        <label>Name</label>
        <input
          value={proposal.name}
          onChange={(e) => onUpdate(kind, proposal.key, 'name', e.target.value)}
          placeholder="Asset name"
          className={nameEmpty ? 'input-error' : ''}
        />
        {nameEmpty && <span className="field-error">Name is required</span>}
      </div>
      <div className="form-group full-width">
        <label>Description</label>
        <textarea
          value={proposal.description}
          onChange={(e) => onUpdate(kind, proposal.key, 'description', e.target.value)}
          rows={2}
          placeholder="Description"
        />
      </div>
      <div className="form-group full-width">
        <label>Visual Description</label>
        <textarea
          value={proposal.visual_description}
          onChange={(e) => onUpdate(kind, proposal.key, 'visual_description', e.target.value)}
          rows={2}
          placeholder="Visual description for image generation"
        />
      </div>
      {sceneNumbers.length > 0 && (
        <p className="asset-card-scenes">
          Appears in scene{sceneNumbers.length !== 1 ? 's' : ''}:{' '}
          {sceneNumbers.join(', ')}
        </p>
      )}
      {proposal.is_duplicate && proposal.existing_asset_name && (
        <p className="asset-card-duplicate-note">
          Matches existing asset &ldquo;{proposal.existing_asset_name}&rdquo;
          {proposal.existing_asset_id ? ` (#${proposal.existing_asset_id})` : ''}
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// ApprovalFooter — preview + submit controls for selected proposals
// ---------------------------------------------------------------------------

function ApprovalFooter({
  selectedChars,
  selectedEnvs,
  invalidSelected,
  canSubmit,
  approving,
  showPreview,
  onTogglePreview,
  onApprove,
  error,
}: {
  selectedChars: EditableProposal[];
  selectedEnvs: EditableProposal[];
  invalidSelected: boolean;
  canSubmit: boolean;
  approving: boolean;
  showPreview: boolean;
  onTogglePreview: () => void;
  onApprove: () => void;
  error: string | null;
}) {
  const total = selectedChars.length + selectedEnvs.length;
  return (
    <div className="asset-approval-footer">
      {total > 0 && (
        <button
          type="button"
          className="btn-secondary"
          onClick={onTogglePreview}
        >
          {showPreview ? 'Hide Preview' : `Preview Selected (${total})`}
        </button>
      )}
      <button
        type="button"
        className="btn-primary"
        onClick={onApprove}
        disabled={!canSubmit}
        title={
          invalidSelected
            ? 'Fix empty names before approving'
            : total === 0
              ? 'Select at least one proposal'
              : 'Submit selected proposals'
        }
      >
        {approving ? 'Approving...' : `Approve Selected (${total})`}
      </button>
      {invalidSelected && (
        <span className="field-error">Selected proposals must have a name.</span>
      )}
      {error && <div className="alert alert-error">{error}</div>}
      {showPreview && total > 0 && (
        <div className="asset-preview">
          <h4 className="asset-preview-title">Approval Preview</h4>
          {selectedChars.length > 0 && (
            <div className="asset-preview-group">
              <h5>Characters ({selectedChars.length})</h5>
              <ul>
                {selectedChars.map((p) => (
                  <li key={p.key}>
                    <strong>{p.name.trim() || '(unnamed)'}</strong>
                    {p.description && <span> — {p.description}</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {selectedEnvs.length > 0 && (
            <div className="asset-preview-group">
              <h5>Environments ({selectedEnvs.length})</h5>
              <ul>
                {selectedEnvs.map((p) => (
                  <li key={p.key}>
                    <strong>{p.name.trim() || '(unnamed)'}</strong>
                    {p.description && <span> — {p.description}</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// SavedAssetCard — read-only display of a persisted story–asset association
// ---------------------------------------------------------------------------

function SavedAssetCard({
  asset,
  type,
}: {
  asset: Character | Environment;
  type: 'character' | 'environment';
}) {
  return (
    <div className="asset-card asset-card-saved">
      <div className="asset-card-header">
        <span className="asset-card-name">{asset.name}</span>
        <span className="asset-badge asset-badge-saved">{type}</span>
        {asset.status === 'archived' && (
          <span className="asset-badge asset-badge-duplicate">Archived</span>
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
      <p className="asset-card-scenes">Asset #{asset.id}</p>
    </div>
  );
}
