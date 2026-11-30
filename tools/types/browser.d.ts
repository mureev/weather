interface Window {
  YW_BASE?: string;
  YW_PRECISION?: number;
  YW_GEO?: boolean;
  YW_SOURCES?: string[];
  YW_BUILD?: string;
}

interface Navigator {
  readonly standalone?: boolean;
}
