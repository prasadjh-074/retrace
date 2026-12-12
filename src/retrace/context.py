"""Soft route and time priors over a configurable, directed station graph."""
from collections import defaultdict
from datetime import datetime
from functools import lru_cache
import heapq
from math import exp, inf, log1p


class StationGraph:
    def __init__(self, edges, transfer_minutes: float = 5):
        self.edges = defaultdict(list)
        self.transfer = transfer_minutes
        for row in edges:
            self.edges[row["from_code"]].append((row["to_code"], row["route_code"], row["minutes"]))

    @classmethod
    def from_db(cls, conn):
        return cls(conn.execute("SELECT route_code,from_code,to_code,minutes FROM route_edges"))

    @lru_cache(maxsize=256)
    def distances(self, origin: str) -> dict[str, float]:
        queue = [(0.0, origin, "")]
        states = {}
        stations = {}
        while queue:
            minutes, station, line = heapq.heappop(queue)
            if (station, line) in states:
                continue
            states[station, line] = minutes
            stations[station] = min(stations.get(station, inf), minutes)
            for neighbor, next_line, travel in self.edges[station]:
                if (neighbor, next_line) not in states:
                    delay = self.transfer if line and line != next_line else 0
                    heapq.heappush(queue, (minutes + travel + delay, neighbor, next_line))
        return stations

    def context(self, report: dict, item: dict) -> tuple[float | None, float | None]:
        origin, destination, direction = (report.get(k) for k in ("boarding", "destination", "direction"))
        found = item.get("found_station")
        custody = item.get("custody_station")
        arrival = item.get("found_at")
        loss = report.get("lost_at")
        route = time_score = None
        travel = 0.0
        if origin and found:
            from_origin = self.distances(origin)
            travel = from_origin.get(found, 0.0)
            target = destination or direction
            total = from_origin.get(target, inf)

            def compatibility(station):
                if station not in from_origin:
                    return .30
                distance = from_origin[station]
                if total < inf:
                    remainder = self.distances(station).get(target, inf)
                    if remainder < inf:
                        detour = max(0, distance + remainder - total)
                        # At most a modest directional attenuation for ambiguous input.
                        from_direction = from_origin.get(direction, inf)
                        conflict = direction and direction != target and from_direction < inf and (
                            from_direction + self.distances(direction).get(target, inf) > total + 7
                        )
                        return .20 + (.63 if conflict else .80) * exp(-detour / 24)
                return .20 + .80 * exp(-distance / 55)

            route = compatibility(found)
            if custody and custody != found:
                route = max(route, .8 * compatibility(custody))
        if isinstance(loss, datetime) and isinstance(arrival, datetime):
            elapsed = (arrival - loss).total_seconds() / 60
            if elapsed < -30:
                time_score = .12 + .45 * exp(-(-elapsed - 30) / 120)
            else:
                residual = abs(max(0, elapsed) - travel)
                time_score = .20 + .80 * exp(-log1p(residual / 90) / 1.7)
        return route, time_score
