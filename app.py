from flask import Flask, render_template, request, jsonify, redirect, url_for
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timedelta
from sqlalchemy import desc
import enum


# Create Flask app first
app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///tasks2.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Create db instance
db = SQLAlchemy(app)

# Priority weights (tunable)
URGENCY_WEIGHT = 2.0
IMPORTANCE_WEIGHT = 3.0
DEFERRAL_PENALTY = 1.5
RECENT_DEFER_DECAY_HOURS = 24

class Status(enum.Enum):
    new = 'new'
    active = 'active'
    deferred = 'deferred'
    done = 'done'

class Task(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(256), nullable=False)
    description = db.Column(db.Text, default='')
    tags = db.Column(db.String(256), default='')  # comma-separated
    context = db.Column(db.String(128), default='')
    estimate_minutes = db.Column(db.Integer, default=0)
    interruption_source = db.Column(db.String(128), default='')
    status = db.Column(db.Enum(Status), default=Status.new)
    urgency = db.Column(db.Integer, default=1)      # 1-5
    importance = db.Column(db.Integer, default=1)   # 1-5
    deferral_count = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.now)
    last_updated = db.Column(db.DateTime, default=datetime.now)
    deferred_until = db.Column(db.DateTime, nullable=True)
    css_class = db.Column(db.String(64), default='normal')

    def priority_score(self):
        score = 0.0
        score += URGENCY_WEIGHT * self.urgency
        score += IMPORTANCE_WEIGHT * self.importance
        # deferral penalty: each deferral reduces priority unless enough time passed
        if self.status == Status.deferred and self.deferred_until:
            now = datetime.now()
            if self.deferred_until > now:
                score -= DEFERRAL_PENALTY * self.deferral_count
        return score
    
class ActiveTask(db.Model):
    active_task_id = db.Column(db.Integer, primary_key=True, nullable=True)

def init_db():
    with app.app_context():
        db.create_all()

# Initialize database tables
init_db()

@app.route('/')
def index():
    # Ensure there's always an active task record
    if not ActiveTask.query.first():
        db.session.add(ActiveTask(active_task_id=None))
        db.session.commit()
    tasks = Task.query.filter(Task.status != Status.done).all()
    # compute dynamic ordering
    tasks.sort(key=lambda t: t.priority_score(), reverse=True)
    return render_template('index.html', tasks=tasks)

@app.route('/queue')
def queue():
    tasks = Task.query.filter(Task.status != Status.done).all()
    # compute dynamic ordering
    tasks.sort(key=lambda t: t.priority_score(), reverse=True)
    return render_template('_task_queue.html', tasks=tasks)

@app.route('/capture', methods=['POST'])
def capture():
    data = request.form
    title = data.get('title', '').strip()
    if not title:
        return "Title required", 400
    task = Task(
        title=title,
        description=data.get('description',''),
        tags=data.get('tags',''),
        context=data.get('context',''),
        estimate_minutes=int(data.get('estimate',0) or 0),
        interruption_source=data.get('source',''),
        urgency=int(data.get('urgency',1)),
        importance=int(data.get('importance',1)),
        status=Status.active
    )
    db.session.add(task)
    db.session.commit()
    if False: #'HX-Request' in request.headers:
        print("HTMX request detected, returning task row")
        # return updated queue row
        tasks = Task.query.filter(Task.status != Status.done).all()
        tasks.sort(key=lambda t: t.priority_score(), reverse=True)
        return render_template('_task_row.html', task=task)
    return redirect(url_for('queue'))

@app.route('/task/<int:task_id>/update', methods=['POST'])
def update_task(task_id):
    task = Task.query.get_or_404(task_id)
    data = request.form
    # simple field updates
    for field in ['title','description','tags','context','interruption_source']:
        if field in data:
            setattr(task, field, data.get(field))
    if 'estimate' in data:
        task.estimate_minutes = int(data.get('estimate') or 0)
    if 'urgency' in data:
        task.urgency = int(data.get('urgency') or 1)
    if 'importance' in data:
        task.importance = int(data.get('importance') or 1)
    if 'status' in data:
        task.status = Status(data.get('status'))
    if data.get('defer_until'):
        try:
            task.deferred_until = datetime.fromisoformat(data.get('defer_until'))
            task.status = Status.deferred
            task.deferral_count += 1
        except ValueError:
            pass
    task.last_updated = datetime.now()
    db.session.commit()
    return render_template('_task_row.html', task=task)

@app.route('/task/<int:task_id>/action', methods=['POST'])
def action_task(task_id):
    task = Task.query.get_or_404(task_id)
    action = request.form.get('action')
    if action == 'complete':
        task.status = Status.done
    elif action == 'defer':
        # simple 1h defer example
        task.status = Status.deferred
        task.deferral_count += 1
        task.deferred_until = datetime.now() + timedelta(hours=1)
    elif action == 'escalate':
        task.importance = min(5, task.importance +1)
    elif action == 'activate':
        task.status = Status.active
        task.deferred_until = None
    task.last_updated = datetime.now()
    db.session.commit()
    # return index which will handle the sorting
    # tasks = Task.query.filter(Task.status != Status.done).all()
    # compute dynamic ordering
    # tasks.sort(key=lambda t: t.priority_score(), reverse=True)
    return redirect(url_for('queue'))

@app.route('/task/<int:task_id>/delete', methods=['POST'])
def delete_task(task_id):
    task = Task.query.get_or_404(task_id)
    db.session.delete(task)
    db.session.commit()
    
    # Return updated queue
    # tasks = Task.query.filter(Task.status != Status.done).all()
    # tasks.sort(key=lambda t: t.priority_score(), reverse=True)
    return redirect(url_for('queue'))

@app.route('/task/<int:task_id>/adjust', methods=['POST'])
def adjust_task(task_id):
    change_active_task(task_id)
    task = Task.query.get_or_404(task_id)
    field = request.form.get('field')
    direction = request.form.get('direction')
    
    if field in ['urgency', 'importance']:
        current_value = getattr(task, field)
        if direction == 'increase':
            new_value = min(5, current_value + 1)
        else:  # decrease
            new_value = max(1, current_value - 1)
        setattr(task, field, new_value)
        task.last_updated = datetime.now()
        db.session.commit()
    
    tasks = Task.query.filter(Task.status != Status.done).all()
    tasks.sort(key=lambda t: t.priority_score(), reverse=True)
    return render_template('_task_queue.html', tasks=tasks)

def set_active_task(task_id):
    task = Task.query.get(task_id)
    if task is not None:
        setattr(task, 'css_class', 'highlighted')
        db.session.commit()

def change_active_task(task_id):
    # get the current active task ID
    active_task = ActiveTask.query.first()
    highlighted_task_id = getattr(active_task, 'active_task_id')
    if highlighted_task_id is not None:
        # Reset the previous active task's CSS class
        previous_task = Task.query.get(highlighted_task_id)
        if previous_task is not None:
            setattr(previous_task, 'css_class', 'normal')
    # change the current active task ID
    setattr(active_task, 'active_task_id', task_id)
    db.session.commit()
    # highlight the new active task
    set_active_task(task_id)
    

if __name__ == '__main__':
    app.run(debug=True)