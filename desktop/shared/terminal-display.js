import {exec, theme, notify} from 'herdr';
// Capture the originating window, including its light/dark preference, before
// asynchronous preparation or a separate window can change the active view.
export function viewerExec(command, args=[], options={}) {
 const t=theme(), colors={fg:t.foreground,bg:t.background};
 if (!Object.values(colors).every(c=>/^#[0-9a-f]{6}$/i.test(c)))
  throw Error('Cannot determine this window’s terminal colors. Reopen the window before starting an agent.');
 return exec('env', ['BOLLARD_TERMINAL_DISPLAY='+JSON.stringify(colors), command, ...args], options);
}

// Opening an existing stream skips the launcher. Save just the preference;
// older remote helpers can still open the conversation.
export async function rememberStreamDisplay(stream, cwd, on) {
 try {
  const result = await viewerExec('repo_herdr.py', ['_remember-display', stream], {cwd, on});
  if (result.code) throw Error(result.stderr || 'Host helper unavailable');
 } catch (error) {
  notify({title:'Could not remember stream colours', body:String(error), level:'warning'});
 }
}
