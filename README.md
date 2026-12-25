# TaskPulse — Simple Task Planner

A zero-dependency task planner with a web dashboard and command-line interface. Add tasks, choose what matters most, set due dates, note what needs to happen first, and undo or redo changes.

## How Tasks Are Organized

| Feature | Code file | What it does |
|---|---|---|---|
| Suggested task order | `core/min_heap.py` | Keeps the most urgent unfinished task easy to find |
| Task lookup | `core/hash_map.py` | Finds, updates, or removes a task by its ID |
| Change history | `core/history_dll.py` | Lets you undo or redo recent changes |
| Task queue | `core/queue.py` | Keeps ready tasks in the order you added them |
| Search | `core/trie.py` | Finds task titles and tags as you type |
| Task connections | `core/dependency_graph.py` | Tracks which tasks need to be finished first and prevents circular requirements |

## Quickstart

### 1. Run Unit & Integration Tests
```bash
python -m unittest discover -s tests -v
```

### 2. Run the Web Dashboard + REST API
```bash
python app.py --port 8080
```
Open `http://127.0.0.1:8080` in your browser.
- New installations start with an empty task list.
- **Ctrl+Z / Ctrl+Y**: Undo / Redo mutations across all 6 structures.
- **Tasks**: Add, edit, complete, search, and sort tasks by importance or due date.
- **Task plan**: See what to start next, what needs to be done first, and what may be late.
- **Changes**: Review recent changes and undo or redo them.
- **How it works**: Explore how the app sorts, finds, and connects tasks.

### 3. Host it for free on PythonAnywhere

PythonAnywhere serves Python apps through WSGI. This project includes `wsgi.py` for that purpose.

1. Create a free [PythonAnywhere Beginner account](https://www.pythonanywhere.com/registration/register/beginner/), then add a web app using **Manual Configuration**.
2. In a Bash console, clone the project:
   ```bash
   git clone https://github.com/revanthkailasa/TaskPulse.git
   ```
3. In the **Web** tab, set the source and working directory to `/home/yourusername/TaskPulse`.
4. Open the WSGI configuration file linked in that tab and replace its contents with:
   ```python
   import sys

   project_home = "/home/yourusername/TaskPulse"
   if project_home not in sys.path:
       sys.path.insert(0, project_home)

   from wsgi import application
   ```
   Replace `yourusername` with your PythonAnywhere username.
5. Reload the web app and open `https://yourusername.pythonanywhere.com`.

Tasks are saved on the host in `data/tasks.json`; that private data file is intentionally excluded from GitHub.

### 4. Deploy on Vercel

The project includes Vercel's Python entry-point configuration in `pyproject.toml`.
To deploy it:

1. Push the project to GitHub.
2. In Vercel, choose **Add New → Project** and import the `TaskPulse` repository.
3. Keep the root directory set to the repository root, then click **Deploy**.
4. Open the Vercel URL when the deployment finishes.

Vercel's function filesystem is not persistent. On Vercel, TaskPulse keeps tasks
in the running function's memory, so data may reset after a cold start and may
differ between function instances. Use a persistent database before relying on
it for important or shared tasks. No external Python packages are needed.

### 5. Use the CLI
```bash
python cli.py list
python cli.py next
python cli.py plan
python cli.py search groceries
python cli.py add "Pick up dry cleaning" --priority 2 --hours 18 --tags errands,clothes
python cli.py complete T-003
python cli.py history
python cli.py undo
python cli.py stats
```

## REST API Endpoints

- `GET /api/tasks` · `POST /api/tasks`
- `GET /api/tasks/:id` · `PUT /api/tasks/:id` · `DELETE /api/tasks/:id`
- `POST /api/tasks/:id/complete` · `POST /api/tasks/:id/reopen` · `POST /api/tasks/:id/enqueue`
- `POST /api/tasks/:id/dependencies` · `DELETE /api/tasks/:id/dependencies`
- `GET /api/search?q=<prefix>`
- `GET /api/history` · `POST /api/undo` · `POST /api/redo`
- `GET /api/queue` · `GET /api/queue/next-best` · `POST /api/queue/enqueue-ready` · `POST /api/queue/dequeue`
- `GET /api/schedule/plan`
- `GET /api/ds/snapshot?trie_prefix=<prefix>`
