interface Window {
  YW_BASE?: string;
  YW_PRECISION?: number;
  YW_GEO?: boolean;
  YW_SOURCES?: string[];
  YW_CREDIT_NAMES?: Partial<Record<import('./api').SourceKey, readonly [string, string]>>;
  YW_BUILD?: string;
  YW_DIAGNOSTICS?: {
    handleDialogKeys(event: KeyboardEvent, dismiss: () => void): void;
    placeAttempts?: typeof import('./place-attempts').placeAttempts;
  };
}

interface Navigator {
  readonly standalone?: boolean;
}
