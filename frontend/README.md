# Roblox AI Reels Studio

Roblox AI Reels Studio is a dark-themed AI production studio interface for creating AI-powered Roblox storytelling video reels. The frontend provides a dashboard, sidebar navigation, and placeholder pages for story generation, character management, storyboard planning, AI video generation, voice studio, asset library, and settings.

## Technology Stack

- **React** (with TypeScript)
- **Vite** (build tool and dev server)
- **CSS** (dark professional theme with CSS variables)
- **Hash-based client-side routing** (no external router dependencies)

## Prerequisites

- Node.js (v18 or later recommended)
- npm (bundled with Node.js)

## Installation

```bash
cd frontend
npm install
```

## Development Server

```bash
npm run dev
```

The dev server starts at `http://localhost:5173`. API requests prefixed with `/api` are proxied to the backend at `http://127.0.0.1:8000`.

## Production Build

```bash
npm run build
```

This runs TypeScript type-checking and Vite production build, outputting static files to `dist/`.

## Folder Structure

```
frontend/
├── index.html              # Entry HTML page
├── vite.config.ts          # Vite configuration (dev server, /api proxy, path aliases)
├── tsconfig.app.json       # TypeScript app configuration
├── .env                    # Local environment variables (not committed)
├── .env.example            # Example environment variables (committed)
├── package.json            # Node.js dependencies and scripts
├── package-lock.json       # Locked dependency versions
├── public/
│   └── favicon.svg         # Application favicon
├── src/
│   ├── main.tsx            # React entry point
│   ├── index.css           # Global dark-theme CSS variables
│   ├── App.tsx             # App shell with hash-based routing
│   ├── App.css             # App-level styles
│   ├── api/
│   │   ├── config.ts       # API base URL and endpoint config
│   │   └── client.ts       # Typed fetch wrapper (get, post, put, del, healthCheck)
│   ├── components/
│   │   ├── layout/
│   │   │   ├── Sidebar.tsx     # Sidebar navigation
│   │   │   ├── Icons.tsx       # Inline SVG icon components
│   │   │   └── Sidebar.css     # Sidebar styles
│   │   └── dashboard/
│   │       ├── StatCard.tsx        # Dashboard stat card
│   │       ├── ProjectCard.tsx     # Project card display
│   │       ├── RecentProjects.tsx  # Recent projects list
│   │       ├── ProductionWorkflow.tsx  # Production workflow stages
│   │       └── Dashboard.css       # Dashboard styles
│   ├── pages/
│   │   ├── Dashboard.tsx   # Main dashboard (sample data)
│   │   ├── Projects.tsx    # Projects page (placeholder)
│   │   ├── Story.tsx       # Story generator (placeholder)
│   │   ├── Characters.tsx  # Characters page (placeholder)
│   │   ├── Storyboard.tsx  # Storyboard page (placeholder)
│   │   ├── Video.tsx       # AI video generation (placeholder)
│   │   ├── Voice.tsx       # Voice studio (placeholder)
│   │   ├── Assets.tsx      # Asset library (placeholder)
│   │   └── Settings.tsx    # Settings page (placeholder)
│   └── types/
│       └── index.ts        # Shared TypeScript types
```

## Backend API Connection

The frontend connects to a FastAPI backend running locally:

| Setting | Value |
|---------|-------|
| API proxy prefix | `/api` |
| Backend development address | `http://127.0.0.1:8000` |
| Environment variable | `VITE_API_BASE_URL` |

Configure the backend URL in `frontend/.env`:

```env
VITE_API_BASE_URL=http://127.0.0.1:8000
```

The Vite dev server proxies requests to `/api/*` to the backend address. See `vite.config.ts` for proxy configuration.

## Project Status

- **Implemented:** Dashboard with sample/demo data, sidebar navigation, API config client, dark theme, hash-based routing, all 9 page placeholders.
- **Not yet implemented:** Backend project-management integration, real API-driven features (story generation, project CRUD, video generation, voice, assets).
- Some pages are currently placeholders with no backend integration. See individual page components for details.
