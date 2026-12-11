import { useState } from 'react';

import { OrganizerEvidenceWorkspace } from './components/OrganizerEvidenceWorkspace';
import { useBackendHealth } from './hooks/useBackendHealth';
import { useCompetitions } from './hooks/useCompetitions';
import { AppLayout } from './layouts/AppLayout';
import { DashboardPage } from './pages/DashboardPage';
import { PlaceholderPage } from './pages/PlaceholderPage';
import type { NavSectionId } from './types/navigation';

export function App() {
  const [activeSection, setActiveSection] = useState<NavSectionId>('dashboard');
  const backend = useBackendHealth();
  const competitions = useCompetitions();

  return (
    <AppLayout
      activeSection={activeSection}
      onSelectSection={setActiveSection}
      backend={backend}
    >
      {activeSection === 'dashboard' ? (
        <DashboardPage
          backend={backend}
          competitions={competitions}
          onOpenEvidenceWorkspace={() => setActiveSection('evidence')}
        />
      ) : activeSection === 'evidence' ? (
        <OrganizerEvidenceWorkspace competitions={competitions} />
      ) : (
        <PlaceholderPage
          section={activeSection}
          backend={backend}
          competitions={competitions}
        />
      )}
    </AppLayout>
  );
}

export default App;
