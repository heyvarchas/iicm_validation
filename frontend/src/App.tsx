import { useState } from 'react';

import { useBackendHealth } from './hooks/useBackendHealth';
import { AppLayout } from './layouts/AppLayout';
import { DashboardPage } from './pages/DashboardPage';
import { PlaceholderPage } from './pages/PlaceholderPage';
import type { NavSectionId } from './types/navigation';

export function App() {
  const [activeSection, setActiveSection] = useState<NavSectionId>('dashboard');
  const backend = useBackendHealth();

  return (
    <AppLayout
      activeSection={activeSection}
      onSelectSection={setActiveSection}
      backend={backend}
    >
      {activeSection === 'dashboard' ? (
        <DashboardPage backend={backend} />
      ) : (
        <PlaceholderPage section={activeSection} backend={backend} />
      )}
    </AppLayout>
  );
}

export default App;
