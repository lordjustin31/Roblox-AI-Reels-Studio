import { useState, useEffect } from 'react';
import { Sidebar } from '@/components/layout/Sidebar';
import { Dashboard } from '@/pages/Dashboard';
import { Projects } from '@/pages/Projects';
import { Story } from '@/pages/Story';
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

  useEffect(() => {
    const handleHashChange = () => {
      const path = getPathFromHash();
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
      <Sidebar
        activeItem={activeItem}
        onItemSelect={(id) => {
          setActiveItem(id);
          window.location.hash = NAV_ID_TO_PATH[id];
        }}
        isCollapsed={isCollapsed}
        onToggle={() => setIsCollapsed((prev) => !prev)}
      />
      <div className="app-main">
        <PageComponent />
      </div>
    </div>
  );
}

export default App;
