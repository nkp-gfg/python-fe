"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Loader2,
  AlertCircle,
  Clock,
  Users,
  LogIn,
  Plane,
  TrendingUp,
} from "lucide-react";
import { fetchBoardingProgress } from "@/lib/api";
import { buildBoardingProgressAreaOption } from "@/components/dashboard/echarts-option-builders";
import { EChart } from "@/components/ui/echarts";
import { getStatusColor } from "@/components/dashboard/workbench-utils";
import type { BoardingProgressResponse, ProgressDataPoint, FlightMilestone } from "@/lib/types";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

interface BoardingProgressProps {
  flightNumber: string;
  origin: string;
  date: string;
}

function formatTime(ts: string): string {
  const date = new Date(ts);
  return date.toLocaleString("en-US", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function MilestoneItem({ milestone }: { milestone: FlightMilestone }) {
  const status = milestone.status || "\u2014";
  const previousStatus = milestone.previousStatus || "\u2014";
  return (
    <div className="flex items-center gap-2">
      <span className="text-xs text-muted-foreground">Status</span>
      <span className="text-xs font-mono text-muted-foreground">{previousStatus}</span>
      <span className="text-xs text-muted-foreground">{"\u2192"}</span>
      <Badge
        variant="outline"
        className={cn("px-1.5 py-0 text-[10px] font-semibold border-transparent", getStatusColor(milestone.status ?? ""))}
      >
        {status}
      </Badge>
      <span className="text-xs font-mono">{formatTime(milestone.timestamp)}</span>
    </div>
  );
}

function ProgressChart({ 
  checkinSeries, 
  boardingSeries,
  totalPassengers,
}: { 
  checkinSeries: ProgressDataPoint[];
  boardingSeries: ProgressDataPoint[];
  totalPassengers: number;
}) {
  // Simple timeline visualization
  const checkinPoints = checkinSeries.length;
  const boardingPoints = boardingSeries.length;
  const timelineData = useMemo(() => {
    const points = new Map<string, { timestamp: string; checkedIn: number; boarded: number }>();

    checkinSeries.forEach((point) => {
      const existing = points.get(point.timestamp);
      points.set(point.timestamp, {
        timestamp: point.timestamp,
        checkedIn: point.cumulativeCount,
        boarded: existing?.boarded ?? 0,
      });
    });

    boardingSeries.forEach((point) => {
      const existing = points.get(point.timestamp);
      points.set(point.timestamp, {
        timestamp: point.timestamp,
        checkedIn: existing?.checkedIn ?? 0,
        boarded: point.cumulativeCount,
      });
    });

    let lastCheckedIn = 0;
    let lastBoarded = 0;

    return Array.from(points.values())
      .sort((a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime())
      .map((point) => {
        lastCheckedIn = Math.max(lastCheckedIn, point.checkedIn);
        lastBoarded = Math.max(lastBoarded, point.boarded);

        return {
          label: formatTime(point.timestamp),
          timestamp: point.timestamp,
          checkedIn: lastCheckedIn,
          boarded: lastBoarded,
        };
      });
  }, [boardingSeries, checkinSeries]);
  const option = useMemo(() => buildBoardingProgressAreaOption({ data: timelineData }), [timelineData]);

  if (checkinPoints === 0 && boardingPoints === 0) {
    return (
      <div className="h-32 flex items-center justify-center text-muted-foreground text-sm">
        No progress data available
      </div>
    );
  }

  // Calculate current counts
  const currentCheckins = checkinSeries[checkinSeries.length - 1]?.cumulativeCount || 0;
  const currentBoarded = boardingSeries[boardingSeries.length - 1]?.cumulativeCount || 0;

  const checkinPct = totalPassengers > 0 ? (currentCheckins / totalPassengers) * 100 : 0;
  const boardingPct = totalPassengers > 0 ? (currentBoarded / totalPassengers) * 100 : 0;

  return (
    <div className="space-y-4">
      <EChart option={option} className="h-[260px]" ariaLabel="Boarding Progress Timeline" />

      <div className="grid gap-3 md:grid-cols-2">
        <div className="rounded-lg border bg-emerald-50/60 p-3 dark:bg-emerald-900/10">
          <div className="flex items-center justify-between text-sm">
            <div className="flex items-center gap-2">
              <LogIn className="h-4 w-4 text-emerald-600" />
              <span>Checked In</span>
            </div>
            <span className="font-mono font-medium">
              {currentCheckins} / {totalPassengers}
            </span>
          </div>
          <div className="mt-1 text-xs text-muted-foreground">{Math.round(checkinPct)}% of total passengers</div>
          {checkinSeries.length > 0 && (
            <div className="mt-2 flex justify-between text-xs text-muted-foreground">
              <span>Started: {formatTime(checkinSeries[0].timestamp)}</span>
              <span>Latest: {formatTime(checkinSeries[checkinSeries.length - 1].timestamp)}</span>
            </div>
          )}
        </div>

        <div className="rounded-lg border bg-purple-50/60 p-3 dark:bg-purple-900/10">
          <div className="flex items-center justify-between text-sm">
            <div className="flex items-center gap-2">
              <Plane className="h-4 w-4 text-purple-600" />
              <span>Boarded</span>
            </div>
            <span className="font-mono font-medium">
              {currentBoarded} / {totalPassengers}
            </span>
          </div>
          <div className="mt-1 text-xs text-muted-foreground">{Math.round(boardingPct)}% of total passengers</div>
          {boardingSeries.length > 0 && (
            <div className="mt-2 flex justify-between text-xs text-muted-foreground">
              <span>Started: {formatTime(boardingSeries[0].timestamp)}</span>
              <span>Latest: {formatTime(boardingSeries[boardingSeries.length - 1].timestamp)}</span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function QuickStats({ data }: { data: BoardingProgressResponse }) {
  const checkins = data.checkinProgress?.data || [];
  const boardings = data.boardingProgress?.data || [];
  
  const totalCheckedIn = checkins.length > 0 ? (checkins[checkins.length - 1]?.cumulativeCount || 0) : 0;
  const totalBoarded = boardings.length > 0 ? (boardings[boardings.length - 1]?.cumulativeCount || 0) : 0;
  const notCheckedIn = data.totalPassengers - totalCheckedIn;

  return (
    <div className="grid grid-cols-4 gap-2 mb-4">
      <div className="text-center p-2 rounded-md bg-muted/50">
        <div className="text-xl font-bold">{data.totalPassengers}</div>
        <div className="text-[10px] text-muted-foreground uppercase">Total</div>
      </div>
      <div className="text-center p-2 rounded-md bg-emerald-50 dark:bg-emerald-900/20">
        <div className="text-xl font-bold text-emerald-600">{totalCheckedIn}</div>
        <div className="text-[10px] text-muted-foreground uppercase">Checked In</div>
      </div>
      <div className="text-center p-2 rounded-md bg-purple-50 dark:bg-purple-900/20">
        <div className="text-xl font-bold text-purple-600">{totalBoarded}</div>
        <div className="text-[10px] text-muted-foreground uppercase">Boarded</div>
      </div>
      <div className="text-center p-2 rounded-md bg-amber-50 dark:bg-amber-900/20">
        <div className="text-xl font-bold text-amber-600">{notCheckedIn}</div>
        <div className="text-[10px] text-muted-foreground uppercase">Remaining</div>
      </div>
    </div>
  );
}

export function BoardingProgress({ 
  flightNumber, 
  origin, 
  date 
}: BoardingProgressProps) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["boardingProgress", flightNumber, origin, date],
    queryFn: () => fetchBoardingProgress(flightNumber, origin, date),
    enabled: !!flightNumber,
    refetchInterval: 15000, // Auto-refresh every 15 seconds during active boarding
  });

  if (isLoading) {
    return (
      <Card>
        <CardContent className="flex items-center justify-center py-12">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          <span className="text-muted-foreground">Loading progress...</span>
        </CardContent>
      </Card>
    );
  }

  if (error) {
    return (
      <Card>
        <CardContent className="flex items-center justify-center py-12">
          <AlertCircle className="mr-2 h-4 w-4 text-destructive" />
          <span className="text-destructive">Failed to load progress</span>
        </CardContent>
      </Card>
    );
  }

  if (!data) {
    return (
      <Card>
        <CardContent className="flex flex-col items-center justify-center py-12">
          <Clock className="h-8 w-8 mb-2 text-muted-foreground opacity-50" />
          <span className="text-muted-foreground">No data available</span>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="pb-2">
        <div className="flex items-center justify-between">
          <div>
            <CardTitle className="text-base flex items-center gap-2">
              <TrendingUp className="h-4 w-4" />
              Boarding Progress
            </CardTitle>
            <CardDescription>
              Check-in and boarding rates for {flightNumber}
            </CardDescription>
          </div>
          {data.totalPassengers > 0 && (
            <Badge variant="outline" className="font-mono">
              <Users className="h-3 w-3 mr-1" />
              {data.totalPassengers} PAX
            </Badge>
          )}
        </div>
      </CardHeader>
      <CardContent>
        {/* Quick Stats */}
        <QuickStats data={data} />

        {/* Progress Chart */}
        <ProgressChart 
          checkinSeries={data.checkinProgress?.data ?? []}
          boardingSeries={data.boardingProgress?.data ?? []}
          totalPassengers={data.totalPassengers}
        />

        {/* Milestones */}
        {(data.milestones ?? []).length > 0 && (
          <div className="mt-4 pt-4 border-t space-y-2">
            <span className="text-xs font-medium text-muted-foreground uppercase">Milestones</span>
            {data.milestones.map((m, index) => (
              <MilestoneItem 
                key={`${m.timestamp}-${index}`}
                milestone={m}
              />
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
