import React from 'react';
import type { LucideIcon } from 'lucide-react';

export type GlassVariant =
  | 'subtle'
  | 'standard'
  | 'readable'
  | 'solid'
  | 'surface'
  | 'elevated'
  | 'interactive';

interface GlassPanelProps extends React.HTMLAttributes<HTMLDivElement> {
  variant?: GlassVariant;
}

const VARIANT_CLASS_MAP: Record<GlassVariant, string> = {
  subtle: 'glass-subtle',
  standard: 'glass-standard',
  readable: 'glass-readable',
  solid: 'glass-solid',
  surface: 'glass-surface',
  elevated: 'glass-card',
  interactive: 'tm-surface-interactive',
};

export const GlassPanel: React.FC<GlassPanelProps> = ({
  variant = 'surface',
  className = '',
  children,
  ...rest
}) => {
  const baseClass = VARIANT_CLASS_MAP[variant] ?? 'glass-surface';
  return (
    <div className={`${baseClass} ${className}`} {...rest}>
      {children}
    </div>
  );
};

interface GlassPopoverProps extends React.HTMLAttributes<HTMLDivElement> {
  role?: string;
}

export const GlassPopover: React.FC<GlassPopoverProps> = ({ className = '', children, ...rest }) => (
  <div className={`glass-standard glass-popover ${className}`} {...rest}>
    {children}
  </div>
);

interface GlassTooltipProps {
  label: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}

export const GlassTooltip: React.FC<GlassTooltipProps> = ({ label, children, className = '' }) => (
  <div className={`relative group inline-flex ${className}`}>
    {children}
    <div
      role="tooltip"
      className="pointer-events-none opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 transition-opacity duration-150 absolute bottom-full left-1/2 -translate-x-1/2 mb-2 z-40 px-2.5 py-1.5 rounded-lg glass-standard glass-tooltip text-[11px] whitespace-nowrap"
      style={{ color: 'var(--text-primary)' }}
    >
      {label}
    </div>
  </div>
);

interface PageHeaderProps {
  title: string;
  subtitle?: string;
  actions?: React.ReactNode;
  icon?: LucideIcon;
}

export const PageHeader: React.FC<PageHeaderProps> = ({ title, subtitle, actions, icon: Icon }) => (
  <div className="flex flex-wrap items-start justify-between gap-3">
    <div className="min-w-0">
      <h1 className="text-xl font-semibold tracking-tight flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
        {Icon && <Icon className="w-5 h-5 shrink-0" style={{ color: 'var(--accent-primary)' }} />}
        <span className="truncate">{title}</span>
      </h1>
      {subtitle && (
        <p className="text-xs mt-1 leading-relaxed max-w-3xl" style={{ color: 'var(--text-secondary)' }}>
          {subtitle}
        </p>
      )}
    </div>
    {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
  </div>
);

interface EmptyStateProps {
  icon: LucideIcon;
  title: string;
  description?: string;
  action?: React.ReactNode;
}

export const EmptyState: React.FC<EmptyStateProps> = ({ icon: Icon, title, description, action }) => (
  <div className="rounded-2xl p-8 sm:p-10 text-center glass-surface space-y-2.5">
    <div
      className="w-10 h-10 rounded-xl mx-auto flex items-center justify-center tm-icon-tile-warm"
    >
      <Icon className="w-5 h-5" />
    </div>
    <div className="text-sm font-medium" style={{ color: 'var(--text-primary)' }}>
      {title}
    </div>
    {description && (
      <p className="text-xs max-w-md mx-auto leading-relaxed" style={{ color: 'var(--text-muted)' }}>
        {description}
      </p>
    )}
    {action && <div className="pt-2 flex justify-center">{action}</div>}
  </div>
);
