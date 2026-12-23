import { useMemo } from 'react';
import {
  BaseEdge, Controls, Position, ReactFlow,
  type Edge, type EdgeProps, type Node,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import type { CdrSummary } from '../types/api';

const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const utcHours = Array.from({ length: 24 }, (_, hour) => `${String(hour).padStart(2, '0')}:00`);

export function CdrActivityHeatmap({ activity }: { activity: number[][] }) {
  const peak = Math.max(0, ...activity.flat());
  return <section className="tm-surface min-w-0 rounded-lg p-4 space-y-3">
    <h2 className="font-semibold">Activity heatmap</h2>
    <p className="text-sm">Accepted records by weekday and hour (UTC), across the selected file.</p>
    <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Scrollable CDR activity heatmap">
      <table className="w-full min-w-[54rem] border-separate border-spacing-1 text-center text-xs tabular-nums">
        <caption className="sr-only">Accepted records by weekday and hour in UTC</caption>
        <thead><tr>
          <th scope="col">Day</th>
          {utcHours.map((hour) => <th key={hour} scope="col" className="px-0.5 font-medium">{hour}</th>)}
        </tr></thead>
        <tbody>{weekdays.map((day, dayIndex) => <tr key={day}>
          <th scope="row" className="px-1 font-medium">{day}</th>
          {utcHours.map((hour, hourIndex) => {
            const count = activity[dayIndex][hourIndex];
            const intensity = count ? 12 + (35 * count) / peak : 0;
            return <td key={hour} className="rounded-sm px-0.5 py-1.5"
              title={`${day} ${hour} UTC · ${count.toLocaleString()} records`}
              style={{
                background: `color-mix(in srgb, var(--accent-primary) ${intensity}%, var(--glass-solid-bg))`,
              }}>
              {count ? count.toLocaleString() : <><span aria-hidden="true">·</span><span className="sr-only">0</span></>}
            </td>;
          })}
        </tr>)}</tbody>
      </table>
    </div>
    <p className="text-xs">Stronger color shows more records. Peak count per cell is {peak.toLocaleString()}.</p>
  </section>;
}

function SelfConnection({ id, sourceX, sourceY, targetX, targetY, style, label, labelStyle, labelBgStyle }: EdgeProps) {
  return <BaseEdge id={id} style={style}
    path={`M ${sourceX} ${sourceY} C ${sourceX + 44} ${sourceY - 105}, ${targetX - 44} ${targetY - 105}, ${targetX} ${targetY}`}
    label={label} labelX={(sourceX + targetX) / 2} labelY={sourceY - 79}
    labelStyle={labelStyle} labelBgStyle={labelBgStyle} />;
}

const edgeTypes = { selfConnection: SelfConnection };

export function CdrCommunicationGraph({ pairs, pairCount, selectedParty, onSelectParty }: {
  pairs: CdrSummary['top_pairs'];
  pairCount: number;
  selectedParty: string;
  onSelectParty: (party: string) => void;
}) {
  const { nodes, edges } = useMemo(() => {
    const numbers = [...new Set(pairs.flatMap(({ party_a, party_b }) => [party_a, party_b]))];
    const radius = Math.max(145, numbers.length * 26);
    const maxCount = Math.max(1, ...pairs.map((pair) => pair.count));
    const nodes: Node[] = numbers.map((number, index) => {
      const angle = (2 * Math.PI * index) / numbers.length;
      return {
        id: number,
        data: {
          label: <button type="button" className="nopan nodrag nowheel block w-full truncate rounded-md p-2 text-center"
            title={number} aria-label={`Filter records for ${number}`}
            style={{ pointerEvents: 'auto' }}
            onClick={() => onSelectParty(number)}>
            {number}
          </button>,
        },
        position: numbers.length === 1 ? { x: 0, y: 0 } : {
          x: radius * Math.cos(angle),
          y: radius * Math.sin(angle),
        },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: {
          width: 154,
          padding: 0,
          backgroundColor: 'var(--glass-solid-bg)',
          color: 'var(--text-primary)',
          borderColor: selectedParty === number ? 'var(--accent-primary)' : 'var(--border-strong)',
        },
      };
    });
    const edges: Edge[] = pairs.map(({ party_a, party_b, count }) => ({
      id: `${party_a}/${party_b}`,
      source: party_a,
      target: party_b,
      type: party_a === party_b ? 'selfConnection' : 'straight',
      label: count.toLocaleString(),
      ariaLabel: `${party_a} and ${party_b}, ${count} records`,
      style: { stroke: 'var(--accent-primary)', strokeWidth: 1 + (4 * count) / maxCount },
      labelStyle: { fill: 'var(--text-primary)' },
      labelBgStyle: { fill: 'var(--glass-solid-bg)' },
    }));
    return { nodes, edges };
  }, [pairs, selectedParty, onSelectParty]);

  return <section className="tm-surface min-w-0 rounded-lg p-4 space-y-3">
    <h2 className="font-semibold">Communication graph</h2>
    <p className="text-sm">
      Showing {pairs.length.toLocaleString()} of {pairCount.toLocaleString()} number pairs by record count.
      Each line combines records in both directions. Select a number to filter the source records.
    </p>
    <div className="h-96 w-full rounded-md border border-[var(--border-subtle)]"
      role="region" aria-label="CDR communication graph">
      <ReactFlow nodes={nodes} edges={edges} edgeTypes={edgeTypes} fitView fitViewOptions={{ padding: 0.25 }}
        nodesDraggable={false} nodesConnectable={false} nodesFocusable={false}
        elementsSelectable={false} zoomOnScroll={false}>
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
    <details className="text-sm">
      <summary className="cursor-pointer">Number pairs and counts</summary>
      <ul className="space-y-1 pt-2">
        {pairs.map(({ party_a, party_b, count }) => <li key={`${party_a}/${party_b}`}
          className="flex flex-wrap items-center gap-x-2">
          <button type="button" className="underline tm-touch" onClick={() => onSelectParty(party_a)}>{party_a}</button>
          <span aria-hidden="true">↔</span>
          <button type="button" className="underline tm-touch" onClick={() => onSelectParty(party_b)}>{party_b}</button>
          <span className="ml-auto">{count.toLocaleString()} records</span>
        </li>)}
      </ul>
    </details>
  </section>;
}
