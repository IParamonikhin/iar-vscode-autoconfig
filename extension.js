const vscode = require('vscode');
const cp = require('child_process');
const fs = require('fs');
const path = require('path');

const output = vscode.window.createOutputChannel('IAR Auto Config');

function generatorPath(context) {
    return path.join(context.extensionPath, 'new_iar_vscode_config.py');
}

async function resolveIarPath(folder) {
    const iarBuild = vscode.extensions.getExtension('iarsystems.iar-build');
    if (iarBuild) {
        try {
            await iarBuild.activate();
            const selected = await vscode.commands.executeCommand('iar-config.toolchain');
            if (typeof selected === 'string' && selected.trim()) {
                output.appendLine(`Using toolchain selected in IAR Build: ${selected}`);
                return selected;
            }
        } catch (error) {
            output.appendLine(`Cannot query IAR Build toolchain: ${error.message}`);
        }
    }

    const fallback = vscode.workspace
        .getConfiguration('iarAutoConfig', folder.uri)
        .get('iarPath');
    output.appendLine(`Using fallback IAR path: ${fallback}`);
    return fallback;
}

async function runPython(context, folder, extraArgs) {
    const iarPath = await resolveIarPath(folder);
    return new Promise((resolve, reject) => {
        const args = ['-3', generatorPath(context), folder.uri.fsPath, '--iar-path', iarPath, ...extraArgs];

        output.appendLine(`Running: py ${args.map(a => JSON.stringify(a)).join(' ')}`);
        cp.execFile('py', args, { windowsHide: true }, (error, stdout, stderr) => {
            if (stdout) output.append(stdout);
            if (stderr) output.append(stderr);
            if (error) {
                reject(new Error((stderr || stdout || error.message).trim()));
            } else {
                resolve(stdout.trim());
            }
        });
    });
}

function runGenerator(context, folder, force, configurations, modes) {
    const args = [];
    if (force) args.push('--force');
    for (const configuration of configurations) args.push('--configuration', configuration);
    for (const mode of modes) args.push('--mode', mode);
    return runPython(context, folder, args);
}

async function listConfigurations(context, folder) {
    const result = await runPython(context, folder, ['--list-json']);
    return JSON.parse(result);
}

async function containsIarProject(folder) {
    const files = await vscode.workspace.findFiles(
        new vscode.RelativePattern(folder, '**/*.ewp'),
        '**/{Debug,Release,Exe,Obj,List,BrowseInfo}/**',
        1
    );
    return files.length > 0;
}

function configState(folder) {
    const vscodeDir = path.join(folder.uri.fsPath, '.vscode');
    const names = ['launch.json', 'tasks.json', 'iar-vsc.json'];
    const present = names.filter(name => fs.existsSync(path.join(vscodeDir, name)));
    return { present, complete: present.length === names.length };
}

async function chooseGeneration(context, folder) {
    let configurations;
    try {
        configurations = await listConfigurations(context, folder);
    } catch (error) {
        output.show(true);
        vscode.window.showErrorMessage(`Cannot read IAR configurations: ${error.message}`);
        return undefined;
    }
    const selectedConfigurations = await vscode.window.showQuickPick(
        configurations.map(item => ({
            label: item.name,
            description: item.device,
            detail: item.project,
            picked: item.name.toLowerCase().endsWith('_debug')
        })),
        {
            canPickMany: true,
            placeHolder: 'Select IAR configurations to generate',
            title: 'IAR Auto Config — configurations'
        }
    );
    if (!selectedConfigurations || selectedConfigurations.length === 0) return undefined;

    const modeItems = [
        { label: 'Build + Flash + Debug', description: 'Build, download and start C-SPY', mode: 'debug', picked: true },
        { label: 'Build + Flash (no debug)', description: 'Download through CSpyBat and exit', mode: 'flash', picked: true },
        { label: 'Attach (no flash)', description: 'Attach C-SPY without rebuilding or downloading', mode: 'attach', picked: false }
    ];
    const selectedModes = await vscode.window.showQuickPick(modeItems, {
        canPickMany: true,
        placeHolder: 'Select launch actions to generate',
        title: 'IAR Auto Config — actions'
    });
    if (!selectedModes || selectedModes.length === 0) return undefined;
    return {
        configurations: selectedConfigurations.map(item => item.label),
        modes: selectedModes.map(item => item.mode)
    };
}

async function generateForFolder(context, folder, force, notify) {
    const selection = await chooseGeneration(context, folder);
    if (!selection) return;
    try {
        const result = await runGenerator(
            context, folder, force, selection.configurations, selection.modes
        );
        output.appendLine(result);
        if (notify) {
            vscode.window.showInformationMessage(`IAR configuration generated for ${folder.name}.`);
        }
    } catch (error) {
        output.show(true);
        vscode.window.showErrorMessage(`IAR configuration generation failed: ${error.message}`);
    }
}

async function autoGenerate(context) {
    const folders = vscode.workspace.workspaceFolders || [];
    for (const folder of folders) {
        if (!(await containsIarProject(folder))) continue;
        const enabled = vscode.workspace.getConfiguration('iarAutoConfig', folder.uri).get('generateOnOpen');
        if (!enabled) continue;

        const state = configState(folder);
        if (state.present.length === 0) {
            await generateForFolder(context, folder, false, true);
        } else if (!state.complete) {
            output.appendLine(
                `Skipped ${folder.uri.fsPath}: partial .vscode configuration exists (${state.present.join(', ')}).`
            );
        }
    }
}

async function chooseFolder() {
    const folders = vscode.workspace.workspaceFolders || [];
    const iarFolders = [];
    for (const folder of folders) {
        if (await containsIarProject(folder)) iarFolders.push(folder);
    }
    if (iarFolders.length === 0) {
        vscode.window.showWarningMessage('No IAR .ewp project found in the workspace.');
        return undefined;
    }
    if (iarFolders.length === 1) return iarFolders[0];
    const selected = await vscode.window.showQuickPick(
        iarFolders.map(folder => ({ label: folder.name, description: folder.uri.fsPath, folder })),
        { placeHolder: 'Select the IAR workspace folder' }
    );
    return selected && selected.folder;
}

async function regenerate(context) {
    const folder = await chooseFolder();
    if (!folder) return;
    const state = configState(folder);
    if (state.present.length > 0) {
        const answer = await vscode.window.showWarningMessage(
            `Replace generated VS Code configuration in ${folder.name}?`,
            { modal: true },
            'Replace'
        );
        if (answer !== 'Replace') return;
    }
    await generateForFolder(context, folder, true, true);
}

function activate(context) {
    context.subscriptions.push(output);
    context.subscriptions.push(
        vscode.commands.registerCommand('iarAutoConfig.generate', () => regenerate(context))
    );
    autoGenerate(context);
}

function deactivate() {}

module.exports = { activate, deactivate };
