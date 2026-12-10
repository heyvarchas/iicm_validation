export type HealthState = 'healthy' | 'degraded' | 'unhealthy';

export interface ApplicationHealth {
  name: string;
  status: 'up';
  version: string;
  environment: string;
}

export interface DependencyStatus {
  status: HealthState;
  latency_ms: number | null;
  detail: string;
}

export interface WorkerDependencyStatus extends DependencyStatus {
  active_workers: number;
  queues: string[];
}

export interface StorageDependencyStatus extends DependencyStatus {
  directories: string[];
}

export interface DependenciesHealth {
  database: DependencyStatus;
  redis: DependencyStatus;
  worker: WorkerDependencyStatus;
  storage: StorageDependencyStatus;
}

export interface HealthResponse {
  status: HealthState;
  application: ApplicationHealth;
  dependencies_status: HealthState;
  dependencies: DependenciesHealth;
  timestamp: string;
}

export type ConnectionState = 'checking' | 'connected' | 'degraded' | 'offline';
