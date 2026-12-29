export interface TelemetryFrame {
  frameCount: number;
  timestamp: string;
  values: Record<string, number>;
}
