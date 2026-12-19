/**
 * Stories Management page — Roblox AI Reels Studio
 *
 * Lists all saved stories and provides actions to open, create, and delete them.
 *
 * Data fetching:
 *   - GET /api/stories          -> list all saved stories (fetchStories)
 *   - DELETE /api/stories/{id}  -> delete a story + cascade scenes (deleteStory)
 *
 * Reuses existing API client functions and types; no new API functions or
 * backend changes are introduced. Opens a story by navigating to
 * /stories/:id which renders the existing StoryDetail page.
 */

import {
  useState,
  useEffect,
  useCallback,
  useRef,
  type MouseEvent,
} from 'react';
import type { StoryResponse, StoryListResponse, ApiErrorBody } from '@/types';
import {
  fetchStories,
  deleteStory,
  ApiError,
} from '@/api/client';

const INITIAL_PAGE_SIZE = 100;

export function Stories() {
  const [stories, setStories] = useState<StoryResponse[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  // Tracks the story ID currently being deleted, to prevent duplicate DELETE
  // requests and to disable its Delete button while in flight.
  const [deletingStoryId, setDeletingStoryId] = useState<number | null>(null);
  // Tracks the most recent loadStories() call so stale GET responses cannot
  // overwrite newer state from a more recent request.
  const pendingLoads = useRef(0);

  const loadStories = useCallback(async () => {
    const loadId = ++pendingLoads.current;
    setLoading(true);
    setError(null);
    try {
      const data: StoryListResponse = await fetchStories(undefined, 0, INITIAL_PAGE_SIZE);
      // Only apply state from the most recent request; discard results from
      // superseded (stale) GET calls.
      if (loadId === pendingLoads.current) {
        setStories(data.stories);
        setTotal(data.total);
      }
    } catch (err) {
      if (loadId !== pendingLoads.current) {
        // Stale request failed — ignore; a newer request is in flight or done.
        return;
      }
      setError(
        err instanceof ApiError
          ? `Failed to load stories: ${(err.body as ApiErrorBody)?.detail || err.status}`
          : 'Failed to load stories'
      );
    } finally {
      if (loadId === pendingLoads.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    loadStories();
  }, [loadStories]);

  const handleDeleteConfirm = useCallback(async (storyId: number) => {
    // Prevent duplicate DELETE requests for the same story while one is in flight.
    if (deletingStoryId === storyId) {
      return;
    }
    setError(null);
    setDeletingStoryId(storyId);
    try {
      await deleteStory(storyId);
      // Remove immediately so the UI reflects the deletion without waiting for
      // a GET refresh (HTTP 204 returns no body).
      setStories((prev) => prev.filter((s) => s.id !== storyId));
      setTotal((prev) => Math.max(0, prev - 1));
      setSuccess('Story deleted successfully.');
      try {
        await loadStories();
      } catch {
        // Refresh failed after a successful delete. The story is already
        // removed from state; show a non-misleading message without clobbering
        // the success.
        setError('Story deleted, but failed to refresh the story list.');
      }
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `Failed to delete story: ${(err.body as ApiErrorBody)?.detail || err.status}`
          : 'Failed to delete story'
      );
    } finally {
      // Always clear the deleting state, whether the request succeeded or failed.
      if (deletingStoryId === storyId) {
        setDeletingStoryId(null);
      }
    }
  }, [deletingStoryId, loadStories]);

  const openStory = useCallback((storyId: number) => {
    window.location.hash = `/stories/${storyId}`;
  }, []);

  const createNewStory = useCallback(() => {
    window.location.hash = '/story';
  }, []);

  const formatDate = (isoString: string) => {
    try {
      return new Date(isoString).toLocaleDateString(undefined, {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
      });
    } catch {
      return isoString;
    }
  };

  const statusLabel = (status: string) =>
    status.charAt(0).toUpperCase() + status.slice(1).replace('_', ' ');

  const statusColor: Record<string, string> = {
    draft: '#a1a1aa',
    generating: '#3b82f6',
    completed: '#22c55e',
    failed: '#ef4444',
  };

  // ==================================================================
  // RENDER (list view only)
  // ==================================================================
  return (
    <main className="page-container">
      <div className="page-actions">
        <button className="btn-primary" onClick={createNewStory}>
          + New Story
        </button>
      </div>
      <header className="page-header">
        <h1 className="page-title">Saved Stories</h1>
        <p className="page-description">
          Manage your saved stories. {total} story{total !== 1 ? 's' : ''} found.
        </p>
      </header>

      {error && <div className="alert alert-error">{error}</div>}
      {success && <div className="alert alert-success">{success}</div>}

      {loading ? (
        <div className="empty-state">
          <p>Loading stories...</p>
        </div>
      ) : stories.length === 0 ? (
        <div className="empty-state">
          <p>No saved stories yet. Generate a story to get started.</p>
        </div>
      ) : (
        <div className="projects-table-wrap">
          <table className="projects-table">
            <thead>
              <tr>
                <th>Title</th>
                <th>Project</th>
                <th>Language</th>
                <th>Status</th>
                <th>Est. Duration</th>
                <th>Scenes</th>
                <th>Created</th>
                <th className="actions-col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {stories.map((story) => (
                <tr key={story.id} className="story-row">
                  <td className="cell-title">
                    <button
                      className="title-link"
                      onClick={(e: MouseEvent) => {
                        e.stopPropagation();
                        openStory(story.id);
                      }}
                    >
                      {story.title}
                    </button>
                  </td>
                  <td className="cell-project">#{story.project_id}</td>
                  <td className="cell-language">{story.language}</td>
                  <td>
                    <span
                      className="status-badge"
                      style={{
                        color: statusColor[story.status] ?? '#a1a1aa',
                      }}
                    >
                      {statusLabel(story.status)}
                    </span>
                  </td>
                  <td className="cell-duration">
                    {story.estimated_duration_seconds}s
                  </td>
                  <td className="cell-scenes">{story.scenes.length}</td>
                  <td className="cell-date">{formatDate(story.created_at)}</td>
                  <td className="cell-actions">
                    <button
                      className="icon-btn"
                      title="View story"
                      onClick={(e: MouseEvent) => {
                        e.stopPropagation();
                        openStory(story.id);
                      }}
                    >
                      👁
                    </button>
                    <button
                      className="icon-btn btn-delete"
                      title="Delete"
                      disabled={deletingStoryId === story.id}
                      onClick={(e: MouseEvent) => {
                        e.stopPropagation();
                        if (
                          window.confirm(
                            `Are you sure you want to delete "${story.title}"?`
                          )
                        ) {
                          handleDeleteConfirm(story.id);
                        }
                      }}
                    >
                      {deletingStoryId === story.id ? 'Deleting...' : '🗑'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}

