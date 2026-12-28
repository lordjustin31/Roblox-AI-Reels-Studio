import { useState, useEffect, useRef } from 'react';
import type { SceneVideoResponse } from '@/types';
import { fetchSceneVideos, uploadSceneVideo, setVideoPrimary, deleteSceneVideo, videoFileUrl, ApiError } from '@/api/client';

interface SceneVideoManagerProps {
  sceneId: number;
}

export function SceneVideoManager({ sceneId }: SceneVideoManagerProps) {
  const [videos, setVideos] = useState<SceneVideoResponse[]>([]);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [actionLoadingId, setActionLoadingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Mounted status & scene tracking refs
  const isMountedRef = useRef<boolean>(true);
  const currentSceneIdRef = useRef<number>(sceneId);

  // Independent request tracking refs
  const loadRequestIdRef = useRef<number>(0);
  const uploadRequestIdRef = useRef<number>(0);
  const actionRequestIdRef = useRef<number>(0);

  useEffect(() => {
    isMountedRef.current = true;
    currentSceneIdRef.current = sceneId;

    // Invalidate all pending load, upload, and action requests upon scene change
    const currentLoadId = ++loadRequestIdRef.current;
    ++uploadRequestIdRef.current;
    ++actionRequestIdRef.current;

    // Reset uploading and action states on scene change
    setUploading(false);
    setActionLoadingId(null);

    // Immediately clear previous videos and error state, and set loading upon scene change
    setVideos([]);
    setError(null);
    setLoading(true);

    const loadVideos = async () => {
      try {
        const data = await fetchSceneVideos(sceneId);
        if (
          isMountedRef.current &&
          currentSceneIdRef.current === sceneId &&
          currentLoadId === loadRequestIdRef.current
        ) {
          setVideos(data.videos || []);
        }
      } catch (err) {
        if (
          isMountedRef.current &&
          currentSceneIdRef.current === sceneId &&
          currentLoadId === loadRequestIdRef.current
        ) {
          const message = err instanceof ApiError ? err.message : 'Failed to load videos';
          setError(message);
        }
      } finally {
        if (
          isMountedRef.current &&
          currentSceneIdRef.current === sceneId &&
          currentLoadId === loadRequestIdRef.current
        ) {
          setLoading(false);
        }
      }
    };

    loadVideos();

    return () => {
      isMountedRef.current = false;
    };
  }, [sceneId]);

  const handleFileSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;

    // Strict file validation: require valid extension (.mp4, .webm) and exact matching MIME type
    const fileLower = file.name.toLowerCase();
    let expectedMime = '';
    if (fileLower.endsWith('.mp4')) {
      expectedMime = 'video/mp4';
    } else if (fileLower.endsWith('.webm')) {
      expectedMime = 'video/webm';
    } else {
      setError('Only .mp4 and .webm files are accepted');
      return;
    }

    if (file.type !== expectedMime) {
      setError(`Invalid MIME type for file extension (expected ${expectedMime})`);
      return;
    }

    const capturedSceneId = sceneId;
    const currentUploadId = ++uploadRequestIdRef.current;
    setUploading(true);
    setError(null);

    try {
      await uploadSceneVideo(capturedSceneId, file);

      // Refresh list from backend after successful upload
      if (
        isMountedRef.current &&
        currentSceneIdRef.current === capturedSceneId &&
        currentUploadId === uploadRequestIdRef.current
      ) {
        const refreshedData = await fetchSceneVideos(capturedSceneId);
        if (
          isMountedRef.current &&
          currentSceneIdRef.current === capturedSceneId &&
          currentUploadId === uploadRequestIdRef.current
        ) {
          setVideos(refreshedData.videos || []);
          if (fileInputRef.current) {
            fileInputRef.current.value = '';
          }
        }
      }
    } catch (err) {
      if (
        isMountedRef.current &&
        currentSceneIdRef.current === capturedSceneId &&
        currentUploadId === uploadRequestIdRef.current
      ) {
        const message = err instanceof ApiError ? err.message : 'Upload failed';
        setError(message);
      }
    } finally {
      if (
        isMountedRef.current &&
        currentSceneIdRef.current === capturedSceneId &&
        currentUploadId === uploadRequestIdRef.current
      ) {
        setUploading(false);
      }
    }
  };

  const handleSetPrimary = async (videoId: number) => {
    if (actionLoadingId !== null) return;
    const capturedSceneId = sceneId;
    const currentActionId = ++actionRequestIdRef.current;
    setError(null);
    setActionLoadingId(videoId);

    try {
      await setVideoPrimary(videoId);
      if (
        isMountedRef.current &&
        currentSceneIdRef.current === capturedSceneId &&
        currentActionId === actionRequestIdRef.current
      ) {
        setVideos(prev => prev.map(v => ({ ...v, is_primary: v.id === videoId })));
      }
    } catch (err) {
      if (
        isMountedRef.current &&
        currentSceneIdRef.current === capturedSceneId &&
        currentActionId === actionRequestIdRef.current
      ) {
        const message = err instanceof ApiError ? err.message : 'Failed to set primary video';
        setError(message);
      }
    } finally {
      if (
        isMountedRef.current &&
        currentSceneIdRef.current === capturedSceneId &&
        currentActionId === actionRequestIdRef.current
      ) {
        setActionLoadingId(null);
      }
    }
  };

  const handleDelete = async (videoId: number) => {
    if (actionLoadingId !== null) return;
    if (!confirm('Delete this video?')) return;

    const capturedSceneId = sceneId;
    const currentActionId = ++actionRequestIdRef.current;
    setError(null);
    setActionLoadingId(videoId);

    try {
      await deleteSceneVideo(videoId);
      if (
        isMountedRef.current &&
        currentSceneIdRef.current === capturedSceneId &&
        currentActionId === actionRequestIdRef.current
      ) {
        setVideos(prev => prev.filter(v => v.id !== videoId));
      }
    } catch (err) {
      if (
        isMountedRef.current &&
        currentSceneIdRef.current === capturedSceneId &&
        currentActionId === actionRequestIdRef.current
      ) {
        const message = err instanceof ApiError ? err.message : 'Delete failed';
        setError(message);
      }
    } finally {
      if (
        isMountedRef.current &&
        currentSceneIdRef.current === capturedSceneId &&
        currentActionId === actionRequestIdRef.current
      ) {
        setActionLoadingId(null);
      }
    }
  };

  return (
    <div className="scene-video-manager">
      <div className="video-header">
        <h4>Videos</h4>
        <input
          ref={fileInputRef}
          type="file"
          accept="video/mp4,video/webm"
          onChange={handleFileSelect}
          disabled={uploading || loading}
          style={{ display: 'none' }}
        />
        <button
          onClick={() => fileInputRef.current?.click()}
          disabled={uploading || loading}
        >
          {uploading ? 'Uploading...' : 'Upload Video'}
        </button>
      </div>

      {error && <div className="video-error">{error}</div>}

      {loading ? (
        <div className="video-loading">Loading videos...</div>
      ) : videos.length === 0 ? (
        <div className="video-empty">No videos uploaded yet</div>
      ) : (
        <div className="video-list">
          {videos.map(video => (
            <div key={video.id} className="video-item">
              <div className="video-thumbnail">
                <video
                  src={videoFileUrl(video.id)}
                  controls
                  width={200}
                  height={112}
                />
              </div>
              <div className="video-info">
                <span className="video-name">Version v{video.version}</span>
                {video.is_primary && <span className="video-primary-badge">Primary</span>}
              </div>
              <div className="video-actions">
                {!video.is_primary && (
                  <button
                    onClick={() => handleSetPrimary(video.id)}
                    disabled={uploading || actionLoadingId !== null}
                  >
                    {actionLoadingId === video.id ? 'Setting...' : 'Set Primary'}
                  </button>
                )}
                <button
                  onClick={() => handleDelete(video.id)}
                  disabled={uploading || actionLoadingId !== null}
                >
                  {actionLoadingId === video.id ? 'Deleting...' : 'Delete'}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
