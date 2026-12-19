import { useState, useEffect } from 'react';
import { Sidebar } from '@/components/layout/Sidebar';
import { Dashboard } from '@/pages/Dashboard';
import { Projects } from '@/pages/Projects';
import { Story } from '@/pages/Story';
import { StoryDetail } from '@/pages/StoryDetail';
import { Stories } from '@/pages/Stories';
import { Characters } from '@/pages/Characters';
import { Storyboard } from '@/pages/Storyboard';
import { Video } from '@/pages/Video';
import { Voice } from '@/pages/Voice';
import { Assets } from '@/pages/Assets';
import { Settings } from '@/pages/Settings';
import './App.css';

const PAGE_ROUTES: Record<string, () => React.ReactNode> = {
  '/': Dashboard,
  '/dashboard': Dashboard,
  '/projects': Projects,
  '/story': Story,
  '/stories': Stories,
  '/characters': Characters,
  '/storyboard': Storyboard,
  '/video': Video,
  '/voice': Voice,
  '/assets': Assets,
  '/settings': Settings,
};

const NAV_ID_TO_PATH: Record<string, string> = {
  dashboard: '/dashboard',
  projects: '/projects',
  story: '/story',
  stories: '/stories',
  characters: '/characters',
  storyboard: '/storyboard',
  video: '/video',
  voice: '/voice',
  assets: '/assets',
  settings: '/settings',
};

function getPathFromHash(): string {
  const hash = window.location.hash.slice(1);
  return hash || '/';
}

export function App() {
  const [activeItem, setActiveItem] = useState('dashboard');
  const [isCollapsed, setIsCollapsed] = useState(false);
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const [storyId, setStoryId] = useState<number | null>(null);

  useEffect(() => {
    const handleHashChange = () => {
      const path = getPathFromHash();
      const storyMatch = path.match(/^\/stories\/(\d+)$/);
      if (storyMatch) {
        setStoryId(Number(storyMatch[1]));
        return;
      }
      setStoryId(null);
      const navId = Object.entries(NAV_ID_TO_PATH).find(
        ([, p]) => p === path
      )?.[0];
      if (navId) {
        setActiveItem(navId);
      }
    };

    handleHashChange();
    window.addEventListener('hashchange', handleHashChange);
    return () => window.removeEventListener('hashchange', handleHashChange);
  }, []);

  const PageComponent = PAGE_ROUTES[getPathFromHash()] || Dashboard;

  return (
    <div className="app">
      <button
        className="sidebar-mobile-trigger"
        aria-label="Toggle navigation"
        onClick={() => setIsSidebarOpen((prev) => !prev)}
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <line x1="3" y1="12" x2="21" y2="12" />
          <line x1="3" y1="6" x2="21" y2="6" />
          <line x1="3" y1="18" x2="21" y2="18" />
        </svg>
      </button>
      <Sidebar
        activeItem={activeItem}
        onItemSelect={(id) => {
          setActiveItem(id);
          window.location.hash = NAV_ID_TO_PATH[id];
          setIsSidebarOpen(false);
        }}
        isCollapsed={isCollapsed}
        onToggle={() => setIsCollapsed((prev) => !prev)}
        isOpen={isSidebarOpen}
      />
      <div className="app-main">
        {storyId !== null ? (
          <StoryDetail storyId={storyId} />
        ) : (
          <PageComponent />
        )}
      </div>

      {isSidebarOpen && <div className="sidebar-overlay" onClick={() => setIsSidebarOpen(false)} />}
    </div>
  );
}

export default App;
