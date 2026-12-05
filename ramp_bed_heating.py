import re
import sys
import urllib.request
import json

# ==========================================================
# CONFIGURATION: Insert your KX-Bridge IP and port here
# ==========================================================
BRIDGE_BASE_URL = "http://192.168.1.65:7125" 

def get_current_bed_temp():
    url = f"{BRIDGE_BASE_URL}/api/state"
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'OrcaSlicer/1.0'})
        with urllib.request.urlopen(req, timeout=2) as response:
            data = json.loads(response.read().decode('utf-8'))
            # Direct check. No nested fallbacks.
            if 'bed_temp' in data:
                return float(data['bed_temp'])
    except Exception:
        pass # If bridge is unreachable, use default
    return 20.0

def process_gcode(file_path):
    start_temp = get_current_bed_temp()
    
    with open(file_path, 'r', encoding='utf-8') as f:
        lines = f.readlines()
    
    # 1. Search for step in degrees (default 10°C if not specified)
    step_deg = 10
    for line in lines:
        match = re.search(r';\s*RAMP_STEP\s*=\s*(\d+)', line)
        if match:
            step_deg = int(match.group(1))
            break
            
    # 2. Search for G9111 line and its temperatures
    g9111_idx = -1
    bed_target = None
    
    for i, line in enumerate(lines):
        g9111_match = re.search(r'^\s*G9111\s+(.*)', line)
        if g9111_match:
            g9111_idx = i
            params = g9111_match.group(1)
            
            bed_match = re.search(r'bedTemp=(\d+\.?\d*)', params)
            if bed_match:
                val = float(bed_match.group(1))
                if val > 0: bed_target = val
            break # Found G9111, exit loop
            
    # Fallback: if no G9111, search for standard M140/M190 (Plan B)
    if g9111_idx == -1:
        for i, line in enumerate(lines):
            match = re.search(r'^\s*M1[49]0\s+S(\d+\.?\d*)', line)
            if match:
                val = float(match.group(1))
                if val > 0:
                    bed_target = val
                    g9111_idx = i # Use this index as injection point
                    break

    # If no bed heating, exit leaving file intact
    if bed_target is None:
        return
        
    bed_target_int = int(round(bed_target))
    
    # 3. Calculate dynamic steps
    steps = []
    if step_deg == 0:
        steps.append(bed_target_int)
    else:
        current = start_temp
        while current < bed_target_int - 1:
            next_step = current + step_deg
            if next_step >= bed_target_int:
                steps.append(bed_target_int)
                break
            else:
                steps.append(int(round(next_step)))
                current = next_step
        if not steps:
            steps.append(bed_target_int)
            
    # 4. Build the ramp to inject
    ramp_commands = [f"; === Dynamic Pre-Ramp (target: {bed_target_int}°C, start: {start_temp}°C, step: {step_deg}°C) ===\n"]
    
    for i, step_temp in enumerate(steps):
        if step_temp > start_temp:
            ramp_commands.append(f"M190 S{step_temp} ; Step {i+1}: {step_temp}°C\n")
        else:
            ramp_commands.append(f"; Step {i+1} skipped: {step_temp}°C <= {start_temp}°C (already warm)\n")
            
    # Footer and the requested comment
    ramp_commands.append(f"; === End Pre-Ramp ===\n")
    ramp_commands.append("\n") # Empty line for visual separation
    ramp_commands.append("; Starting the original Anycubic Macro\n")
    
    # 5. INJECTION LOGIC
    # Inject directly before the G9111 line
    new_lines = lines[:g9111_idx] + ramp_commands + lines[g9111_idx:]
    
    # 6. Overwrite file
    with open(file_path, 'w', encoding='utf-8') as f:
        f.writelines(new_lines)

if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(1)
    process_gcode(sys.argv[1])
