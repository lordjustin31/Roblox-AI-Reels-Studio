import type { DashboardStats } from '@/types';

interface StatCardProps {
  label: string;
  value: string | number;
  change?: string;
  changePositive?: boolean;
}

export function StatCard({ label, value, change, changePositive }: StatCardProps) {
  return (
    <div className="stat-card">
      <div className="stat-content">
        <span className="stat-label">{label}</span>
        <span className="stat-value">{value}</span>
        {change !== undefined && (
          <span className={`stat-change ${changePositive ? 'stat-change-positive' : ''}`}>
            {change}
          </span>
        )}
      </div>
    </div>
  );
}

export function DashboardStatsGrid({ stats }: { stats: DashboardStats }) {
  return (
    <div className="stats-grid">
      <StatCard label="Total Projects" value={stats.totalProjects} />
      <StatCard label="Videos Generated" value={stats.videosGenerated} />
      <StatCard label="Draft Projects" value={stats.draftProjects} />
    </div>
  );
}