import type { NavigationItem } from '@/types';
import {
  HomeIcon,
  ProjectsIcon,
  StoryIcon,
  CharactersIcon,
  StoryboardIcon,
  VideoIcon,
  VoiceIcon,
  AssetsIcon,
  StoriesIcon,
  SettingsIcon,
} from './Icons';
import './Sidebar.css';

const NAV_ITEMS: NavigationItem[] = [
  { id: 'dashboard', label: 'Dashboard', href: '/', icon: <HomeIcon /> },
  { id: 'projects', label: 'Projects', href: '/projects', icon: <ProjectsIcon /> },
  { id: 'story', label: 'Story Generator', href: '/story', icon: <StoryIcon /> },
  { id: 'characters', label: 'Characters', href: '/characters', icon: <CharactersIcon /> },
  { id: 'storyboard', label: 'Storyboard', href: '/storyboard', icon: <StoryboardIcon /> },
  { id: 'video', label: 'AI Video Generation', href: '/video', icon: <VideoIcon /> },
  { id: 'voice', label: 'Voice Studio', href: '/voice', icon: <VoiceIcon /> },
  { id: 'assets', label: 'Asset Library', href: '/assets', icon: <AssetsIcon /> },
  { id: 'stories', label: 'Saved Stories', href: '/stories', icon: <StoriesIcon /> },
  { id: 'settings', label: 'Settings', href: '/settings', icon: <SettingsIcon /> },
];

export function Sidebar({ activeItem, onItemSelect, isCollapsed, onToggle, isOpen }: { activeItem: string; onItemSelect: (id: string) => void; isCollapsed: boolean; onToggle: () => void; isOpen?: boolean; }) {

  return (
    <aside className={`sidebar ${isCollapsed ? 'sidebar-collapsed' : ''} ${isOpen ? 'sidebar-open' : ''}`}>
      <div className="sidebar-header">
        <button className="brand" aria-label="Roblox AI Reels Studio">
          <svg className="brand-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M12 2L2 7l10 5 10-5-10-5z" />
            <path d="M2 17l10 5 10-5" />
            <path d="M2 12l10 5 10-5" />
          </svg>
          <span className="brand-text">{isCollapsed ? 'RARS' : 'Roblox AI Reels Studio'}</span>
        </button>
        {!isCollapsed && (
          <button className="toggle-btn" onClick={onToggle} aria-label="Collapse sidebar">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <polyline points="18 15 12 9 6 15" />
            </svg>
          </button>
        )}
      </div>

      <nav className="sidebar-nav" role="navigation" aria-label="Main navigation">
        {NAV_ITEMS.map((item) => {
          const isActive = activeItem === item.id;
          return (
            <button
              key={item.id}
              className={`nav-item ${isActive ? 'nav-item-active' : ''}`}
              onClick={() => onItemSelect(item.id)}
              aria-current={isActive ? 'page' : undefined}
            >
              {item.icon}
              <span className="nav-label">{item.label}</span>
            </button>
          );
        })}
      </nav>
    </aside>
  );
}