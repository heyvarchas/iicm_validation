import {
  FileText,
  FolderCheck,
  History,
  LayoutDashboard,
  Menu,
  PlusSquare,
  RefreshCw,
  Settings,
  ShieldCheck,
  X,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { useState } from 'react';

import { StatusBadge } from '../components/StatusBadge';
import type { BackendHealthHookResult } from '../hooks/useBackendHealth';
import type { NavSectionId } from '../types/navigation';

interface AppLayoutProps {
  activeSection: NavSectionId;
  onSelectSection: (section: NavSectionId) => void;
  backend: BackendHealthHookResult;
  children: ReactNode;
}

const NAV_ITEMS: Array<{
  id: NavSectionId;
  label: string;
  icon: typeof LayoutDashboard;
  badge?: string;
}> = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'new-submission', label: 'New Submission', icon: PlusSquare },
  { id: 'evidence', label: 'Organizer Evidence', icon: FolderCheck, badge: 'Itch 7' },
  { id: 'history', label: 'Submission History', icon: History },
  { id: 'reports', label: 'Reports', icon: FileText, badge: 'Soon' },
  { id: 'settings', label: 'Settings', icon: Settings },
];

export function AppLayout({
  activeSection,
  onSelectSection,
  backend,
  children,
}: AppLayoutProps) {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const connectionLabel =
    backend.connectionState === 'connected'
      ? 'API Connected'
      : backend.connectionState === 'degraded'
        ? 'API Degraded'
        : backend.connectionState === 'offline'
          ? 'API Offline'
          : 'Connecting';

  const handleSelect = (id: NavSectionId) => {
    onSelectSection(id);
    setMobileMenuOpen(false);
  };

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between bg-surface">
      <div>
        <div className="flex h-16 items-center gap-3 border-b border-slate-800/90 px-5">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md border border-slate-700 bg-elevated text-sky-400">
            <ShieldCheck className="h-5 w-5" aria-hidden="true" />
          </div>
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold tracking-tight text-slate-100">
              TSG Submission Validator
            </p>
            <p className="truncate font-mono text-[11px] text-slate-500">
              IIT Kharagpur · IICM 9.0
            </p>
          </div>
        </div>

        <nav aria-label="Main navigation" className="px-3 py-4">
          <p className="px-2.5 pb-2 text-[11px] font-medium uppercase tracking-wider text-slate-500">
            Workspace
          </p>
          <ul className="space-y-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const isActive = activeSection === item.id;
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => handleSelect(item.id)}
                    aria-current={isActive ? 'page' : undefined}
                    className={`flex w-full items-center justify-between rounded-md px-2.5 py-2 text-sm font-medium transition-colors ${
                      isActive
                        ? 'bg-elevated text-slate-100 ring-1 ring-inset ring-slate-700/80'
                        : 'text-slate-400 hover:bg-elevated/50 hover:text-slate-200'
                    }`}
                  >
                    <span className="flex items-center gap-2.5">
                      <Icon
                        className={`h-4 w-4 ${
                          isActive ? 'text-sky-400' : 'text-slate-500'
                        }`}
                        aria-hidden="true"
                      />
                      {item.label}
                    </span>
                    {item.badge && (
                      <span className="rounded border border-slate-800 bg-canvas px-1.5 py-0.5 font-mono text-[10px] text-slate-500">
                        {item.badge}
                      </span>
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        </nav>
      </div>

      <div className="border-t border-slate-800/90 p-4">
        <div className="rounded-md border border-slate-800 bg-canvas/80 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-medium uppercase tracking-wider text-slate-500">
              Backend Status
            </span>
            <button
              type="button"
              onClick={backend.refresh}
              title="Refresh backend connection status"
              className="rounded p-1 text-slate-400 transition-colors hover:bg-elevated hover:text-slate-200"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${backend.isRefreshing ? 'animate-spin' : ''}`}
                aria-hidden="true"
              />
            </button>
          </div>
          <div className="mt-2">
            <StatusBadge tone={backend.connectionState} label={connectionLabel} />
          </div>
          <p className="mt-2 font-mono text-[11px] text-slate-500">
            {backend.health
              ? `v${backend.health.application.version} · ${backend.health.dependencies.worker.active_workers} worker`
              : backend.error
                ? 'Health check failed'
                : 'Probing /api/v1/health'}
          </p>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-canvas text-slate-100">
      {/* Desktop Sidebar */}
      <aside className="hidden w-64 shrink-0 border-r border-slate-800/90 lg:block">
        <div className="sticky top-0 h-screen">{sidebarContent}</div>
      </aside>

      {/* Mobile Sidebar Overlay */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/70"
            onClick={() => setMobileMenuOpen(false)}
          />
          <aside className="relative z-10 w-64 max-w-[80vw] border-r border-slate-800">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(false)}
              aria-label="Close navigation menu"
              className="absolute right-3 top-4 rounded-md p-1.5 text-slate-400 hover:bg-elevated hover:text-slate-200"
            >
              <X className="h-4 w-4" />
            </button>
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-4 border-b border-slate-800/90 bg-canvas/95 px-4 backdrop-blur sm:px-8">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open navigation menu"
              className="rounded-md border border-slate-800 bg-surface p-2 text-slate-300 hover:bg-elevated lg:hidden"
            >
              <Menu className="h-4 w-4" />
            </button>
            <div>
              <p className="text-xs font-medium text-slate-400">
                Technology Students&apos; Gymkhana · Digital Arts Cup
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <StatusBadge tone={backend.connectionState} label={connectionLabel} />
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-8 sm:py-8">
          {children}
        </main>
      </div>
    </div>
  );
}
