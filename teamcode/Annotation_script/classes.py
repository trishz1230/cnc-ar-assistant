class Point:

    def __init__ (self, xcoord=0.0, ycoord=0.0, zcoord=0.0) -> None:
        self.xcoord = xcoord
        self.ycoord = ycoord
        self.zcoord = zcoord
        self.point = self.getCoords()

    def getCoords(self) -> tuple:
       return (self.xcoord, self.ycoord, self.zcoord)

    def setCoords(self, xcoord, ycoord, zcoord) -> None:
        self.xcoord = xcoord
        self.ycoord = ycoord
        self.zcoord = zcoord
        self.point = self.getCoords()

    def calcDistance(self, other_point) -> float:
        return ((self.xcoord - other_point.xcoord)**2 + (self.ycoord - other_point.ycoord)**2 + (self.zcoord - other_point.zcoord)**2)**0.5


class Move:

    commands = {"G0": "Rapid Positioning", "G1": "Straight Pass", "G2": "Curved Tool Path", "G3": "Curved Tool Path",
                "G81": "Drilling Operation", "G82": "Drilling Operation", "G83": "Drilling Operation"} # add more

    def __init__(self, command, old_point, new_point, mode, feedrate, spindle_speed, tool=1) -> None:
        self.command = command
        self.mode = mode
        self.new_point = new_point
        self.old_point = old_point
        self.feedrate = feedrate
        self.spindle_speed = spindle_speed
        self.tool = tool

    def get_operation(self):
        return self.commands[self.command]

    def get_new_point(self):
        return self.new_point

    def find_direction(self):
        if self.new_point.xcoord > self.old_point.xcoord:
            x_direction = "east"
        elif self.new_point.xcoord < self.old_point.xcoord:
            x_direction = "west"
        else:
            x_direction = "none"

        if self.new_point.ycoord > self.old_point.ycoord:
            y_direction = "north"
        elif self.new_point.ycoord < self.old_point.ycoord:
            y_direction = "south"
        else:
            y_direction = "none"

        if self.new_point.zcoord > self.old_point.zcoord:
            z_direction = "up"
        elif self.new_point.zcoord < self.old_point.zcoord:
            z_direction = "down"
        else:
            z_direction = "none"

        return (x_direction, y_direction, z_direction)


class System:

    def __init__(self, move_list, mode, units='mm') -> None:
        self.move_list = move_list
        self.mode = mode
        self.units = units

    def print_state(self, i) -> str:
        move = self.move_list[i]
        op = move.get_operation()
        n = i + 1
        if move.command == "G0":
            return f"    Toolpath {n} is a rapid positioning move at spindle speed {int(move.spindle_speed)} RPM."
        return f"    Toolpath {n} is a {op.lower()}, running at a feedrate of {move.feedrate} {self.units}/min with the spindle at {int(move.spindle_speed)} RPM."

    def run_through_states(self) -> list:
        raw = self.get_segments()
        string_list = []
        for seg_num, (segment, start, end) in enumerate(raw, 1):
            range_str = f"toolpaths {start} through {end}" if start != end else f"toolpath {start}"
            header = f"Segment {seg_num} spans {range_str}:"
            print(header)
            string_list.append(header)
            for offset, move in enumerate(segment):
                line = self.print_state(start - 1 + offset)
                print(line)
                string_list.append(line)
            print()
        self.state = 0
        return string_list

    def get_segments(self) -> list:
        # splits move_list into segments on every G0
        # returns list of (segment, start_index, end_index) tuples, 1-based to match run_through_states
        segments = []
        current_segment = []
        current_start = None
        for i, move in enumerate(self.move_list):
            if move.command == "G0":
                if current_segment:
                    segments.append((current_segment, current_start, i))
                current_segment = []
                current_start = None
            else:
                if current_start is None:
                    current_start = i + 1  # 1-based
                current_segment.append(move)
        if current_segment:
            segments.append((current_segment, current_start, len(self.move_list)))
        return segments
    def is_closed_loop(self, segment, tolerance=0.01) -> bool:
        # skip entry plunge if first move is pure Z (no XY motion)
        start = 1 if (len(segment) > 1 and
                      segment[0].find_direction()[0] == "none" and
                      segment[0].find_direction()[1] == "none") else 0
        start_point = segment[start].old_point
        end_point = segment[-1].new_point
        return start_point.calcDistance(end_point) <= tolerance

    def is_constant_z(self, segment) -> bool:
        # skip entry plunge if first move is pure Z, then check Z stays flat
        start = 1 if (len(segment) > 1 and
                      segment[0].find_direction()[0] == "none" and
                      segment[0].find_direction()[1] == "none") else 0
        z_values = ([move.old_point.zcoord for move in segment[start:]] +
                    [segment[-1].new_point.zcoord])
        return max(z_values) - min(z_values) <= 0.01

    def get_bounding_box(self, segment) -> tuple:
        # returns (min_x, max_x, min_y, max_y) covered by a segment
        xs = [move.old_point.xcoord for move in segment] + [segment[-1].new_point.xcoord]
        ys = [move.old_point.ycoord for move in segment] + [segment[-1].new_point.ycoord]
        return (min(xs), max(xs), min(ys), max(ys))

    def get_signed_area(self, segment) -> float:
        # shoelace formula on the XY path -> positive = CCW travel, negative = CW travel
        # used together with spindle direction to tell climb vs conventional
        points = [segment[0].old_point] + [move.new_point for move in segment]
        area = 0
        for i in range(len(points) - 1):
            area += points[i].xcoord * points[i + 1].ycoord - points[i + 1].xcoord * points[i].ycoord
        return area / 2

    def get_climb_or_conventional(self, segment) -> str:
        # only meaningful for closed loops (pocket walls / profile cuts)
        if not self.is_closed_loop(segment):
            return "n/a"
        area = self.get_signed_area(segment)
        travel = "ccw" if area > 0 else "cw"
        # with M3 (cw spindle): ccw travel = climb. with M4 (ccw spindle): cw travel = climb.
        if self.mode == "cw":
            return "climb" if travel == "ccw" else "conventional"
        else:
            return "climb" if travel == "cw" else "conventional"

    def check_drill_tap(self, segment) -> bool:
        # canned cycle commands are an unambiguous tell
        if all(move.command in ("G81", "G82", "G83") for move in segment):
            return True

        # manual drill plunge: walk forward while Z is going down, then check it
        # comes back up — a complete drill cycle is always down then up, no XY motion
        x = 0
        while x < len(segment) and segment[x].find_direction()[2] == "down":
            x += 1

        went_down = x > 0
        came_back_up = x < len(segment) and segment[x].find_direction()[2] == "up"
        return went_down and came_back_up

    def classify_segment(self, segment) -> str:
        if self.check_drill_tap(segment):
            return "drilling"

        if self.is_closed_loop(segment):
            return "closed cut (pocketing/profile)"

        if self.is_constant_z(segment):
            return "facing"

        return "open cut"

    def get_facing_z(self, segment) -> float:
        # returns the Z level of the flat cutting pass (skips the entry plunge)
        start = 1 if (len(segment) > 1 and
                      segment[0].find_direction()[0] == "none" and
                      segment[0].find_direction()[1] == "none") else 0
        return round(segment[start].old_point.zcoord, 4)

    def analysis_of_toolpaths(self) -> list:
        raw = self.get_segments()
        segments = [s for s, _, _ in raw]
        boxes = [self.get_bounding_box(seg) for seg in segments]

        # classify every segment first
        classified = []
        for i, (segment, start, end) in enumerate(raw):
            label = self.classify_segment(segment)
            if label == "closed cut (pocketing/profile)":
                matches = [j for j in range(len(segments)) if boxes[j] == boxes[i]]
                if len(matches) > 1:
                    label = "finishing" if i == max(matches) else "roughing"
                else:
                    label = "pocketing"
                label += f" ({self.get_climb_or_conventional(segment)})"
            classified.append((label, segment, start, end))

        # merge consecutive facing segments that share the same Z level
        # a G0 reposition between two facing passes at the same Z is still one facing operation
        merged = []
        i = 0
        while i < len(classified):
            label, segment, start, end = classified[i]
            if label == "facing":
                z = self.get_facing_z(segment)
                combined_segments = [segment]
                combined_end = end
                j = i + 1
                while j < len(classified):
                    next_label, next_seg, next_start, next_end = classified[j]
                    if next_label == "facing" and abs(self.get_facing_z(next_seg) - z) <= 0.01:
                        combined_segments.append(next_seg)
                        combined_end = next_end
                        j += 1
                    else:
                        break
                merged.append(("facing", combined_segments, start, combined_end))
                i = j
            else:
                merged.append((label, [segment], start, end))
                i += 1

        # print merged results
        results = []
        raw_lookup = {id(s): (st, en) for s, st, en in raw}
        for seg_num, (label, segs, start, end) in enumerate(merged, 1):
            range_str = f"toolpaths {start} through {end}" if start != end else f"toolpath {start}"
            tool_num = segs[0][0].tool
            header = f"Segment {seg_num} is a {label} operation using Tool {tool_num}, covering {range_str}."
            print(header)
            results.append(header)
            for k, segment in enumerate(segs):
                st, en = raw_lookup[id(segment)]
                # print the G0 approach move that precedes this sub-segment
                approach = self.print_state(st - 2)
                print(approach)
                results.append(approach)
                for offset in range(len(segment)):
                    line = self.print_state(st - 1 + offset)
                    print(line)
                    results.append(line)

            print()

        return results
