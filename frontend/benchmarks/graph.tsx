import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { ThemeProvider } from '../src/contexts/ThemeContext';
import { WorkspaceProvider } from '../src/context/WorkspaceContext';
import { EvidenceGraphCanvas } from '../src/components/EvidenceGraphCanvas';
import { syntheticInvestigation } from '../src/test/fixtures/adaptiveGraphFixture';
import '../src/index.css';

const requested = Number(new URLSearchParams(location.search).get('size'));
const size = [50, 250, 1000, 5000].includes(requested) ? requested : 50;
const data = syntheticInvestigation(size);
performance.mark('graph-mount');
createRoot(document.getElementById('root')!).render(<ThemeProvider><BrowserRouter><WorkspaceProvider>
  <main style={{ padding: 16 }}><EvidenceGraphCanvas investigationId="synthetic-benchmark"
    rawNodes={data.nodes} rawEdges={data.edges} /></main>
</WorkspaceProvider></BrowserRouter></ThemeProvider>);
