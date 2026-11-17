import re
import classes as c
import tool_library as t


def has_m(line, n):
    """Return True if the line contains an M-code matching n, allowing leading zeros.
    Examples: has_m(line, 3) matches 'M3' and 'M03'.
    Matches only whole M-code tokens (avoid matching M30 when looking for M3 because M30 != M3).
    """
    try:
        n_int = int(n)
    except (TypeError, ValueError):
        return False
    return re.search(r"\bM0*%d\b" % n_int, line) is not None


def separate_coords(list_of_coords) -> tuple: # gets coordinates from a list of strings and returns them as a tuple of floats
    xcoord = 0
    ycoord = 0
    zcoord = 0
    for coord in list_of_coords:
        if coord.startswith("X"):
            xcoord = float(coord[1:])
        elif coord.startswith("Y"):
            ycoord = float(coord[1:])
        elif coord.startswith("Z"):
            zcoord = float(coord[1:])
    return (xcoord, ycoord, zcoord)

def find_new_point(initial_point, seperated_coords, position): # finds the new point based on the initial point and the coordinates
    if position == "absolute":
        new_point = c.Point(seperated_coords[0], seperated_coords[1], seperated_coords[2])
    elif position == "relative":
        new_point = c.Point(initial_point.xcoord + seperated_coords[0],
                            initial_point.ycoord + seperated_coords[1],
                            initial_point.zcoord + seperated_coords[2])
    return new_point


def parse_lines(file, mode, feedrate=15, spindle_speed=2000, tool=1, position="absolute"): # parses the lines of the file and returns a list of Move objects
    move_list = []
    initial_point = c.Point()
    current_tool = tool
    for line in file:
        line = line.strip()
        if line.startswith("(") or line == "":  # skip comments and blank lines
            continue
        if has_m(line, 5) or has_m(line, 30) or has_m(line, 2): # if program stops, break out of the loop
            break

        if "G90" in line:
            position = "absolute"
        elif "G91" in line:
            position = "relative"

        # track tool changes (T01 M06 or just T1)
        mT = re.search(r"T(\d+)", line)
        if mT and has_m(line, 6):
            current_tool = int(mT.group(1))

        if "G" in line:
            # find the G-command token (e.g., G0, G1, G81) and the rest of the line
            m = re.search(r"(G\d+)", line)
            if not m:
                continue
            raw_cmd = m.group(1)
            command = 'G' + str(int(raw_cmd[1:]))
            rest = line[m.end():].strip()
            list_of_coords = rest.split()
            seperated_coords = separate_coords(list_of_coords)
            new_point = find_new_point(initial_point, seperated_coords, position)


            # checks feedrate and spindle speed
            if "F" in line:
                feedrate_index = line.find("F")
                try:
                    feedrate = float(line[feedrate_index+1:].split()[0])
                except ValueError:
                    pass
            if "S" in line:
                spindle_speed_index = line.find("S")
                try:
                    spindle_speed = float(line[spindle_speed_index+1:].split()[0])
                except ValueError:
                    pass

            # adds the move to the list if the command is valid
            if command in c.Move.commands:
                move_list.append(c.Move(command, initial_point, new_point,
                                        mode, feedrate, spindle_speed, current_tool))

            initial_point = new_point

    return move_list


# opens the file
filepath = input("Enter file name or full path:")
try:
    move_list = []
    with open(filepath, 'r') as file:
        feedrate = 15
        spindle_speed = 2000
        position = "absolute"  # default; overridden by G90 or G91
        units = "mm"      # default; overridden by G20 or G21
        initial_tool = 1  # default; overridden by first T M06 before spindle start

        for line in file:
            line = line.strip()
            if line.startswith("(") or line == "":
                continue

            if "G20" in line:
                units = "inches"
            elif "G21" in line:
                units = "mm"
            if "G91" in line:
                position = "relative"

            mT = re.search(r"T(\d+)", line)
            if mT and has_m(line, 6):
                initial_tool = int(mT.group(1))
            if has_m(line, 3): # M03 = clockwise spindle rotation
                mode = "cw"
                mF = re.search(r'F([0-9]*\.?[0-9]+)', line)
                if mF:
                    feedrate = float(mF.group(1))
                mS = re.search(r'S([0-9]*\.?[0-9]+)', line)
                if mS:
                    spindle_speed = float(mS.group(1))
                move_list = parse_lines(file, mode, feedrate, spindle_speed, initial_tool, position) # type: ignore
                break
            elif has_m(line, 4):
                mode = "ccw"
                mF = re.search(r'F([0-9]*\.?[0-9]+)', line)
                if mF:
                    feedrate = float(mF.group(1))
                mS = re.search(r'S([0-9]*\.?[0-9]+)', line)
                if mS:
                    spindle_speed = float(mS.group(1))
                move_list = parse_lines(file, mode, feedrate, spindle_speed, initial_tool, position) # type: ignore
                break

        system = c.System(move_list, mode, units)
        analysis_output = system.analysis_of_toolpaths()

        output_path = filepath.rsplit(".", 1)[0] + "_output.txt"
        with open(output_path, "w") as out:
            for line in analysis_output:
                out.write(line + "\n")

        t.create_tool_library(output_path)

except FileNotFoundError:
    print("File does not exist.")
