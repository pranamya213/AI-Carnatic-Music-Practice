import os
import json
from werkzeug.utils import secure_filename
from flask import Blueprint, render_template, request, redirect, url_for, flash, current_app, send_from_directory, abort, jsonify
from flask_login import login_required, current_user
from app.utilities.decorators import role_required
from app.models.lesson import Lesson
from app.models.user import User
from app.models.practice_attempt import PracticeAttempt
from app.models.practice_session import PracticeSession
from app.models.practice_run import PracticeRun
from app.models.swara_attempt import SwaraAttempt
from app.extensions import db
from app.services.pitch_analyzer import analyze_pitch_for_lesson
from app.services.swara_mapper import analyze_swaras_for_lesson
from app.services.practice_evaluator import (
    evaluate_swara_attempt,
    evaluate_run,
    validate_attempt
)

dashboard_bp = Blueprint('dashboard', __name__)

ALLOWED_EXTENSIONS = {'wav', 'mp3', 'm4a'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

@dashboard_bp.route('/student', methods=['GET', 'POST'])
@login_required
@role_required('student')
def student():
    if request.method == 'POST':
        teacher_code = request.form.get('teacher_code')
        if teacher_code:
            teacher = User.query.filter_by(teacher_code=teacher_code, role='teacher').first()
            if teacher:
                if teacher in current_user.teachers:
                    flash('Already connected with this teacher.', 'info')
                else:
                    current_user.teachers.append(teacher)
                    db.session.commit()
                    flash(f'Successfully connected with {teacher.name}.', 'success')
            else:
                flash('Teacher code not found.', 'danger')
        return redirect(url_for('dashboard.student'))

    teacher_ids = [t.id for t in current_user.teachers]
    if teacher_ids:
        lessons = Lesson.query.filter(Lesson.teacher_id.in_(teacher_ids)).order_by(Lesson.created_at.desc()).all()
        categories = {}
        for lesson in lessons:
            cat = lesson.category
            if cat not in categories:
                categories[cat] = 0
            categories[cat] += 1
    else:
        categories = {}
        
    return render_template('dashboard/student.html', categories=categories)

@dashboard_bp.route('/student/lessons/category/<string:category>')
@login_required
@role_required('student')
def student_category_lessons(category):
    teacher_ids = [t.id for t in current_user.teachers]
    if not teacher_ids:
        return redirect(url_for('dashboard.student'))
        
    lessons = Lesson.query.filter(
        Lesson.teacher_id.in_(teacher_ids),
        Lesson.category == category
    ).order_by(Lesson.exercise_number.asc().nullslast(), Lesson.created_at.desc()).all()
    
    return render_template('dashboard/category_lessons.html', category=category, lessons=lessons)

@dashboard_bp.route('/student/lessons/<int:lesson_id>')
@login_required
@role_required('student')
def student_lesson_details(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    teacher_ids = [t.id for t in current_user.teachers]
    if lesson.teacher_id not in teacher_ids:
        abort(403)
    attempts = PracticeAttempt.query.filter_by(lesson_id=lesson.id, student_id=current_user.id).order_by(PracticeAttempt.created_at.desc()).all()
    return render_template('dashboard/lesson_details.html', lesson=lesson, attempts=attempts, is_teacher=False)

@dashboard_bp.route('/student/lessons/<int:lesson_id>/reference-swara-data', methods=['GET'])
@login_required
@role_required('student')
def student_lesson_reference_swara_data(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    teacher_ids = [t.id for t in current_user.teachers]
    if lesson.teacher_id not in teacher_ids:
        abort(403)

    if not lesson.swara_data_filename or lesson.swara_analysis_status != 'Ready':
        return jsonify({'error': 'Teacher reference swara analysis is not available for this lesson.'}), 404

    file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], lesson.swara_data_filename)
    if not os.path.exists(file_path):
        return jsonify({'error': 'Teacher reference swara analysis file not found.'}), 404

    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            swara_data = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        current_app.logger.error(f"Error reading swara analysis file for lesson {lesson.id}: {e}")
        return jsonify({'error': 'Failed to read reference swara data.'}), 500

    frames = swara_data.get('frames', [])
    response_data = {
        'lesson_id': lesson.id,
        'title': lesson.title,
        'raga': lesson.raga,
        'shruti': lesson.shruti,
        'tala': lesson.tala,
        'laya': lesson.laya,
        'expected_swara_sequence': lesson.expected_swara_sequence,
        'audio_duration': lesson.audio_duration,
        'tonic_frequency': swara_data.get('tonic_frequency') or lesson.tonic_frequency,
        'analysis_sample_rate': swara_data.get('analysis_sample_rate', 22050),
        'total_frames': len(frames),
        'frames': frames
    }
    return jsonify(response_data), 200

@dashboard_bp.route('/teacher')
@login_required
@role_required('teacher')
def teacher():
    if not current_user.teacher_code:
        current_user.generate_teacher_code()
        db.session.commit()
        
    lessons = Lesson.query.filter_by(teacher_id=current_user.id).order_by(Lesson.category.asc(), Lesson.exercise_number.asc().nullslast(), Lesson.created_at.desc()).all()
    
    # Group lessons by category
    lessons_by_category = {}
    for lesson in lessons:
        cat = lesson.category
        if cat not in lessons_by_category:
            lessons_by_category[cat] = []
        lessons_by_category[cat].append(lesson)
        
    students = current_user.students.all()
    return render_template('dashboard/teacher.html', lessons_by_category=lessons_by_category, students=students)

@dashboard_bp.route('/teacher/lessons/new', methods=['GET', 'POST'])
@login_required
@role_required('teacher')
def create_lesson():
    if request.method == 'POST':
        category = request.form.get('category')
        exercise_name = request.form.get('exercise_name')
        exercise_number = request.form.get('exercise_number')
        if exercise_number:
            try:
                exercise_number = int(exercise_number)
            except ValueError:
                exercise_number = None
        else:
            exercise_number = None
            
        title = request.form.get('title')
        raga = request.form.get('raga')
        shruti = request.form.get('shruti')
        tala = request.form.get('tala')
        laya = request.form.get('laya')
        description = request.form.get('description')
        
        expected_swara_sequence = request.form.get('expected_swara_sequence')
        if expected_swara_sequence:
            expected_swara_sequence = expected_swara_sequence.strip()
        else:
            expected_swara_sequence = None
        
        file = request.files.get('reference_audio')
        filename = None
        
        if file and file.filename != '':
            if allowed_file(file.filename):
                filename = secure_filename(file.filename)
                # Add timestamp to ensure uniqueness
                import time
                filename = f"{int(time.time())}_{filename}"
                file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], filename)
                file.save(file_path)
            else:
                flash('Invalid file format. Allowed formats: WAV, MP3, M4A.', 'danger')
                return redirect(request.url)
        
        
        new_lesson = Lesson(
            teacher_id=current_user.id,
            category=category,
            exercise_name=exercise_name,
            exercise_number=exercise_number,
            title=title,
            raga=raga,
            shruti=shruti,
            tala=tala,
            laya=laya,
            description=description,
            expected_swara_sequence=expected_swara_sequence,
            reference_audio_filename=filename
        )
        
        # Audio Processing
        if filename:
            try:
                from app.services.audio_processor import process_reference_audio
                metadata = process_reference_audio(file_path, current_app.config['UPLOAD_FOLDER'], filename)
                new_lesson.audio_duration = metadata['audio_duration']
                new_lesson.audio_original_sr = metadata['audio_original_sr']
                new_lesson.audio_analysis_sr = metadata['audio_analysis_sr']
                new_lesson.audio_channels = metadata['audio_channels']
                new_lesson.audio_waveform_filename = metadata['audio_waveform_filename']
                new_lesson.audio_processing_status = metadata['audio_processing_status']
                
                # Phase 6: Pitch Analysis
                try:
                    pitch_metadata = analyze_pitch_for_lesson(file_path, current_app.config['UPLOAD_FOLDER'], filename)
                    new_lesson.pitch_analysis_status = pitch_metadata['pitch_analysis_status']
                    new_lesson.pitch_data_filename = pitch_metadata['pitch_data_filename']
                    new_lesson.pitch_plot_filename = pitch_metadata['pitch_plot_filename']
                    new_lesson.pitch_analysis_method = pitch_metadata['pitch_analysis_method']
                    new_lesson.pitch_fmin = pitch_metadata['pitch_fmin']
                    new_lesson.pitch_fmax = pitch_metadata['pitch_fmax']
                    new_lesson.pitch_median = pitch_metadata['pitch_median']
                    new_lesson.pitch_min = pitch_metadata['pitch_min']
                    new_lesson.pitch_max = pitch_metadata['pitch_max']
                    new_lesson.pitch_voiced_percentage = pitch_metadata['pitch_voiced_percentage']
                except Exception as e:
                    current_app.logger.error(f"Error extracting pitch for lesson: {e}")
                    new_lesson.pitch_analysis_status = "Failed"
                    
            except Exception as e:
                current_app.logger.exception(f"Error processing audio for lesson: {e}")
                new_lesson.audio_processing_status = "Failed"
                new_lesson.pitch_analysis_status = "Failed"
        
        db.session.add(new_lesson)
        db.session.commit()
        flash('Lesson created successfully.', 'success')
        return redirect(url_for('dashboard.teacher'))
        
    return render_template('dashboard/teacher_lesson_form.html', action='Create')

@dashboard_bp.route('/teacher/lessons/<int:lesson_id>/edit', methods=['GET', 'POST'])
@login_required
@role_required('teacher')
def edit_lesson(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    if lesson.teacher_id != current_user.id:
        abort(403)
        
    if request.method == 'POST':
        lesson.category = request.form.get('category')
        lesson.exercise_name = request.form.get('exercise_name')
        exercise_number = request.form.get('exercise_number')
        if exercise_number:
            try:
                lesson.exercise_number = int(exercise_number)
            except ValueError:
                lesson.exercise_number = None
        else:
            lesson.exercise_number = None
            
        lesson.title = request.form.get('title')
        lesson.raga = request.form.get('raga')
        lesson.shruti = request.form.get('shruti')
        lesson.tala = request.form.get('tala')
        lesson.laya = request.form.get('laya')
        lesson.description = request.form.get('description')
        
        expected_swara_sequence = request.form.get('expected_swara_sequence')
        if expected_swara_sequence:
            lesson.expected_swara_sequence = expected_swara_sequence.strip()
        else:
            lesson.expected_swara_sequence = None
            
        file = request.files.get('reference_audio')
        if file and file.filename != '':
            if allowed_file(file.filename):
                filename = secure_filename(file.filename)
                import time
                filename = f"{int(time.time())}_{filename}"
                file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], filename)
                file.save(file_path)
                
                # Delete old file
                if lesson.reference_audio_filename:
                    old_path = os.path.join(current_app.config['UPLOAD_FOLDER'], lesson.reference_audio_filename)
                    if os.path.exists(old_path):
                        try:
                            os.remove(old_path)
                        except OSError:
                            pass
                if lesson.audio_waveform_filename:
                    old_wf_path = os.path.join(current_app.config['UPLOAD_FOLDER'], lesson.audio_waveform_filename)
                    if os.path.exists(old_wf_path):
                        try:
                            os.remove(old_wf_path)
                        except OSError:
                            pass
                
                lesson.reference_audio_filename = filename
                
                # Audio Processing for new file
                try:
                    from app.services.audio_processor import process_reference_audio
                    metadata = process_reference_audio(file_path, current_app.config['UPLOAD_FOLDER'], filename)
                    lesson.audio_duration = metadata['audio_duration']
                    lesson.audio_original_sr = metadata['audio_original_sr']
                    lesson.audio_analysis_sr = metadata['audio_analysis_sr']
                    lesson.audio_channels = metadata['audio_channels']
                    lesson.audio_waveform_filename = metadata['audio_waveform_filename']
                    lesson.audio_processing_status = metadata['audio_processing_status']
                    
                    # Phase 6: Pitch Analysis
                    try:
                        pitch_metadata = analyze_pitch_for_lesson(file_path, current_app.config['UPLOAD_FOLDER'], filename)
                        lesson.pitch_analysis_status = pitch_metadata['pitch_analysis_status']
                        lesson.pitch_data_filename = pitch_metadata['pitch_data_filename']
                        lesson.pitch_plot_filename = pitch_metadata['pitch_plot_filename']
                        lesson.pitch_analysis_method = pitch_metadata['pitch_analysis_method']
                        lesson.pitch_fmin = pitch_metadata['pitch_fmin']
                        lesson.pitch_fmax = pitch_metadata['pitch_fmax']
                        lesson.pitch_median = pitch_metadata['pitch_median']
                        lesson.pitch_min = pitch_metadata['pitch_min']
                        lesson.pitch_max = pitch_metadata['pitch_max']
                        lesson.pitch_voiced_percentage = pitch_metadata['pitch_voiced_percentage']
                    except Exception as e:
                        current_app.logger.error(f"Error extracting pitch for lesson edit: {e}")
                        lesson.pitch_analysis_status = "Failed"
                        
                except Exception as e:
                    current_app.logger.exception(f"Error processing audio for lesson edit: {e}")
                    lesson.audio_processing_status = "Failed"
                    lesson.pitch_analysis_status = "Failed"
                    
            else:
                flash('Invalid file format. Allowed formats: WAV, MP3, M4A.', 'danger')
                return redirect(request.url)
                
        db.session.commit()
        flash('Lesson updated successfully.', 'success')
        return redirect(url_for('dashboard.teacher'))
        
    return render_template('dashboard/teacher_lesson_form.html', action='Edit', lesson=lesson)

@dashboard_bp.route('/teacher/lessons/<int:lesson_id>/delete', methods=['POST'])
@login_required
@role_required('teacher')
def delete_lesson(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    if lesson.teacher_id != current_user.id:
        abort(403)
        
    if lesson.reference_audio_filename:
        file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], lesson.reference_audio_filename)
        if os.path.exists(file_path):
            try:
                os.remove(file_path)
            except OSError as e:
                current_app.logger.error(f"Error deleting file {file_path}: {e}")
                
    db.session.delete(lesson)
    db.session.commit()
    flash('Lesson deleted successfully.', 'success')
    return redirect(url_for('dashboard.teacher'))

@dashboard_bp.route('/teacher/lessons/<int:lesson_id>/analyze_pitch', methods=['POST'])
@login_required
@role_required('teacher')
def analyze_pitch_route(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    if lesson.teacher_id != current_user.id:
        abort(403)
        
    if not lesson.reference_audio_filename:
        flash("No reference audio to analyze.", "danger")
        return redirect(url_for('dashboard.teacher_lesson_details', lesson_id=lesson.id))
        
    file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], lesson.reference_audio_filename)
    if not os.path.exists(file_path):
        flash("Reference audio file not found on server.", "danger")
        return redirect(url_for('dashboard.teacher_lesson_details', lesson_id=lesson.id))
        
    try:
        pitch_metadata = analyze_pitch_for_lesson(file_path, current_app.config['UPLOAD_FOLDER'], lesson.reference_audio_filename)
        lesson.pitch_analysis_status = pitch_metadata['pitch_analysis_status']
        lesson.pitch_data_filename = pitch_metadata['pitch_data_filename']
        lesson.pitch_plot_filename = pitch_metadata['pitch_plot_filename']
        lesson.pitch_analysis_method = pitch_metadata['pitch_analysis_method']
        lesson.pitch_fmin = pitch_metadata['pitch_fmin']
        lesson.pitch_fmax = pitch_metadata['pitch_fmax']
        lesson.pitch_median = pitch_metadata['pitch_median']
        lesson.pitch_min = pitch_metadata['pitch_min']
        lesson.pitch_max = pitch_metadata['pitch_max']
        lesson.pitch_voiced_percentage = pitch_metadata['pitch_voiced_percentage']
        db.session.commit()
        flash('Pitch analysis completed successfully.', 'success')
    except Exception as e:
        current_app.logger.error(f"Error extracting pitch manually: {e}")
        lesson.pitch_analysis_status = "Failed"
        db.session.commit()
        flash('Pitch analysis failed. Please try again.', 'danger')
        
    return redirect(url_for('dashboard.teacher_lesson_details', lesson_id=lesson.id))

@dashboard_bp.route('/teacher/lessons/<int:lesson_id>/analyze_swaras', methods=['POST'])
@login_required
@role_required('teacher')
def analyze_swaras_route(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    if lesson.teacher_id != current_user.id:
        abort(403)
        
    if not lesson.pitch_data_filename:
        flash("Phase 6 Pitch Analysis data is missing. Please run Pitch Analysis first.", "danger")
        return redirect(url_for('dashboard.teacher_lesson_details', lesson_id=lesson.id))
        
    if not lesson.shruti:
        flash("Swara analysis requires a valid tonic/shruti.", "danger")
        return redirect(url_for('dashboard.teacher_lesson_details', lesson_id=lesson.id))
        
    try:
        swara_metadata = analyze_swaras_for_lesson(lesson, current_app.config['UPLOAD_FOLDER'])
        lesson.swara_analysis_status = swara_metadata['swara_analysis_status']
        lesson.swara_data_filename = swara_metadata['swara_data_filename']
        lesson.swara_plot_filename = swara_metadata['swara_plot_filename']
        lesson.swara_analysis_method = swara_metadata['swara_analysis_method']
        lesson.tonic_frequency = swara_metadata['tonic_frequency']
        lesson.swara_voiced_percentage = swara_metadata['swara_voiced_percentage']
        db.session.commit()
        flash('Swara mapping completed successfully.', 'success')
    except Exception as e:
        current_app.logger.error(f"Error mapping swaras manually: {e}")
        lesson.swara_analysis_status = "Failed"
        db.session.commit()
        flash('Swara mapping failed. Please try again.', 'danger')
        
    return redirect(url_for('dashboard.teacher_lesson_details', lesson_id=lesson.id))

@dashboard_bp.route('/teacher/lessons/<int:lesson_id>')
@login_required
@role_required('teacher')
def teacher_lesson_details(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    if lesson.teacher_id != current_user.id:
        abort(403)
    return render_template('dashboard/lesson_details.html', lesson=lesson, is_teacher=True)

@dashboard_bp.route('/uploads/lessons/<filename>')
@login_required
def uploaded_file(filename):
    return send_from_directory(current_app.config['UPLOAD_FOLDER'], filename)

@dashboard_bp.route('/student/lessons/<int:lesson_id>/practice', methods=['POST'])
@login_required
@role_required('student')
def upload_practice_recording(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    teacher_ids = [t.id for t in current_user.teachers]
    if lesson.teacher_id not in teacher_ids:
        abort(403)
        
    file = request.files.get('practice_audio')
    if not file or file.filename == '':
        flash('No file selected.', 'danger')
        return redirect(url_for('dashboard.student_lesson_details', lesson_id=lesson.id))
        
    if not allowed_file(file.filename):
        flash('Invalid file format. Allowed formats: WAV, MP3, M4A.', 'danger')
        return redirect(url_for('dashboard.student_lesson_details', lesson_id=lesson.id))
        
    filename = secure_filename(file.filename)
    import time
    filename = f"attempt_{current_user.id}_{lesson.id}_{int(time.time())}_{filename}"
    
    practice_dir = os.path.join(current_app.config['UPLOAD_FOLDER'], 'practice')
    os.makedirs(practice_dir, exist_ok=True)
    
    file_path = os.path.join(practice_dir, filename)
    file.save(file_path)
    
    # Create DB record
    attempt = PracticeAttempt(
        lesson_id=lesson.id,
        student_id=current_user.id,
        practice_audio_filename=filename,
        practice_audio_processing_status="Processing"
    )
    db.session.add(attempt)
    db.session.commit()
    
    # Process audio
    try:
        from app.services.audio_processor import load_audio, validate_audio_file
        is_valid, error_msg = validate_audio_file(file_path)
        if not is_valid:
            raise ValueError(error_msg)
            
        target_sr = 22050
        y, sr, orig_sr, duration, channels = load_audio(file_path, target_sr=target_sr)
        
        attempt.practice_audio_duration = duration
        attempt.practice_audio_original_sr = orig_sr
        attempt.practice_audio_analysis_sr = sr
        attempt.practice_audio_channels = channels
        attempt.practice_audio_processing_status = "Ready"
        
    except Exception as e:
        current_app.logger.exception(f"Error processing practice audio: {e}")
        attempt.practice_audio_processing_status = "Failed"
        flash(f'Processing failed: {str(e)}', 'danger')
    
    db.session.commit()
    if attempt.practice_audio_processing_status == "Ready":
        flash('Practice recording uploaded and processed successfully.', 'success')
        
    return redirect(url_for('dashboard.student_lesson_details', lesson_id=lesson.id))

@dashboard_bp.route('/uploads/practice/<path:filename>')
@login_required
def uploaded_practice_file(filename):
    normalized_filename = filename.replace('\\', '/')
    
    # Verify ownership before serving (matches audio recording, comparison plot, or comparison data)
    attempt = PracticeAttempt.query.filter(
        (PracticeAttempt.practice_audio_filename == normalized_filename) |
        (PracticeAttempt.comparison_plot_filename == normalized_filename) |
        (PracticeAttempt.comparison_data_filename == normalized_filename) |
        (PracticeAttempt.comparison_plot_filename == f"comparison/{normalized_filename}") |
        (PracticeAttempt.comparison_data_filename == f"comparison/{normalized_filename}")
    ).first_or_404()
    
    # Verify access permission: student who owns attempt, teacher of the lesson, or admin
    if current_user.role == 'student':
        if attempt.student_id != current_user.id:
            abort(403)
    elif current_user.role == 'teacher':
        if attempt.lesson.teacher_id != current_user.id:
            abort(403)
    elif current_user.role == 'admin':
        pass
    else:
        abort(403)
        
    practice_dir = os.path.join(current_app.config['UPLOAD_FOLDER'], 'practice')
    if not os.path.exists(os.path.join(practice_dir, normalized_filename)) and os.path.exists(os.path.join(practice_dir, 'comparison', normalized_filename)):
        normalized_filename = f"comparison/{normalized_filename}"
        
    return send_from_directory(practice_dir, normalized_filename)

@dashboard_bp.route('/student/lessons/<int:lesson_id>/practice-attempts/<int:attempt_id>/delete', methods=['POST'])
@login_required
@role_required('student')
def delete_practice_attempt(lesson_id, attempt_id):
    """
    Securely deletes a student's own manually uploaded practice recording and associated files.
    Ensures strict ownership, lesson association, and path traversal protection.
    """
    attempt = PracticeAttempt.query.get_or_404(attempt_id)

    if attempt.student_id != current_user.id or attempt.lesson_id != lesson_id:
        abort(403)

    practice_dir = os.path.abspath(os.path.join(current_app.config['UPLOAD_FOLDER'], 'practice'))

    # Identify associated files to remove
    files_to_delete = []
    if attempt.practice_audio_filename:
        files_to_delete.append(attempt.practice_audio_filename)
    if attempt.comparison_data_filename:
        files_to_delete.append(attempt.comparison_data_filename)
    if attempt.comparison_plot_filename:
        files_to_delete.append(attempt.comparison_plot_filename)

    # Perform path traversal validation and deletion
    for rel_path in files_to_delete:
        normalized_rel = rel_path.replace('\\', '/').strip('/')
        full_path = os.path.abspath(os.path.join(practice_dir, normalized_rel))

        # Security check: must be strictly within practice_dir and not equal to practice_dir
        if not full_path.startswith(practice_dir + os.sep):
            current_app.logger.error(f"Path traversal attempt blocked: {full_path}")
            abort(400)

        # Remove file if it exists on disk
        if os.path.exists(full_path) and os.path.isfile(full_path):
            try:
                os.remove(full_path)
            except OSError as e:
                current_app.logger.error(f"Failed to delete practice file {full_path}: {e}")
                flash(f"Failed to delete recording file: {e}", "danger")
                return redirect(url_for('dashboard.student_lesson_details', lesson_id=lesson_id))

    try:
        db.session.delete(attempt)
        db.session.commit()
        flash("Practice recording deleted successfully.", "success")
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception(f"Error deleting practice attempt record: {e}")
        flash("Failed to delete practice recording database record.", "danger")

    return redirect(url_for('dashboard.student_lesson_details', lesson_id=lesson_id))

@dashboard_bp.route('/student/lessons/<int:lesson_id>/practice/<int:attempt_id>/compare', methods=['POST'])
@login_required
@role_required('student')
def compare_practice_attempt(lesson_id, attempt_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    attempt = PracticeAttempt.query.get_or_404(attempt_id)
    
    if attempt.student_id != current_user.id or attempt.lesson_id != lesson.id:
        abort(403)
        
    student_shruti = request.form.get('student_shruti')
    if not student_shruti:
        student_shruti = lesson.shruti # Default to teacher's shruti
        
    try:
        from app.services.performance_comparator import compare_performances
        from datetime import datetime
        results = compare_performances(lesson, attempt, current_app.config['UPLOAD_FOLDER'], student_shruti)
        
        attempt.comparison_status = results['comparison_status']
        attempt.comparison_data_filename = results['comparison_data_filename']
        attempt.comparison_plot_filename = results['comparison_plot_filename']
        attempt.swara_match_percentage = results['swara_match_percentage']
        attempt.mean_pitch_deviation_cents = results['mean_pitch_deviation_cents']
        attempt.median_pitch_deviation_cents = results['median_pitch_deviation_cents']
        attempt.comparison_method = results['comparison_method']
        attempt.student_tonic_frequency = results['student_tonic_frequency']
        attempt.comparison_created_at = datetime.utcnow()
        
        db.session.commit()
        flash('Comparison completed successfully.', 'success')
        
    except Exception as e:
        current_app.logger.exception(f"Error comparing performance: {e}")
        attempt.comparison_status = "Failed"
        db.session.commit()
        flash(f'Comparison failed: {str(e)}', 'danger')
        
    return redirect(url_for('dashboard.student_lesson_details', lesson_id=lesson.id))

@dashboard_bp.route('/admin')
@login_required
@role_required('admin')
def admin():
    return render_template('dashboard/admin.html')


# ==============================================================================
# Phase 2B: Practice Scoring & Session Integration Endpoints
# ==============================================================================

def _parse_expected_swara_sequence(raw_sequence):
    """Parses expected swara sequence string into list of normalized swara tokens."""
    if not raw_sequence or not isinstance(raw_sequence, str):
        return []
    import re
    cleaned = re.sub(r'[|;,]', ' ', raw_sequence)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    if not cleaned:
        return []
    return [t for t in cleaned.split(' ') if t and t != '|']


@dashboard_bp.route('/student/lessons/<int:lesson_id>/practice-sessions', methods=['POST'])
@login_required
@role_required('student')
def create_practice_session(lesson_id):
    """
    Creates a new practice session for the student on the specified lesson.
    Validates teacher-student connection.
    """
    lesson = Lesson.query.get_or_404(lesson_id)
    teacher_ids = [t.id for t in current_user.teachers]
    if lesson.teacher_id not in teacher_ids:
        return jsonify({'error': 'Unauthorized access to this lesson.'}), 403

    expected_swaras = _parse_expected_swara_sequence(lesson.expected_swara_sequence)
    total_expected = len(expected_swaras)

    payload = request.get_json(silent=True) or {}
    session_mode = payload.get('session_mode', 'self_paced')
    if session_mode not in ('self_paced', 'guided'):
        session_mode = 'self_paced'

    try:
        session = PracticeSession(
            lesson_id=lesson.id,
            student_id=current_user.id,
            session_mode=session_mode,
            total_expected_swaras=total_expected,
            completed_swaras_count=0
        )
        db.session.add(session)
        db.session.commit()

        return jsonify({
            'status': 'success',
            'session': {
                'id': session.id,
                'lesson_id': session.lesson_id,
                'student_id': session.student_id,
                'session_mode': session.session_mode,
                'total_expected_swaras': session.total_expected_swaras,
                'completed_swaras_count': session.completed_swaras_count,
                'created_at': session.created_at.isoformat() if session.created_at else None
            }
        }), 201
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception(f"Error creating practice session: {e}")
        return jsonify({'error': 'Failed to create practice session.'}), 500


@dashboard_bp.route('/student/practice-sessions/<int:session_id>/runs', methods=['POST'])
@login_required
@role_required('student')
def create_practice_run(session_id):
    """
    Starts a new PracticeRun under the given session with sequential run_number.
    Enforces student ownership of the session.
    """
    session = PracticeSession.query.get_or_404(session_id)
    if session.student_id != current_user.id:
        return jsonify({'error': 'Unauthorized access to this practice session.'}), 403

    try:
        # Determine next sequential run_number for this session
        existing_runs = PracticeRun.query.filter_by(session_id=session.id).all()
        if existing_runs:
            next_run_number = max(r.run_number for r in existing_runs) + 1
        else:
            next_run_number = 1

        run = PracticeRun(
            session_id=session.id,
            run_number=next_run_number,
            total_expected_swaras=session.total_expected_swaras,
            completed_swaras_count=0
        )
        db.session.add(run)
        db.session.commit()

        return jsonify({
            'status': 'success',
            'run': {
                'id': run.id,
                'session_id': run.session_id,
                'run_number': run.run_number,
                'total_expected_swaras': run.total_expected_swaras,
                'completed_swaras_count': run.completed_swaras_count,
                'created_at': run.created_at.isoformat() if run.created_at else None
            }
        }), 201
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception(f"Error creating practice run: {e}")
        return jsonify({'error': 'Failed to create practice run.'}), 500


@dashboard_bp.route('/student/practice-runs/<int:run_id>/attempts', methods=['POST'])
@login_required
@role_required('student')
def record_swara_attempt(run_id):
    """
    Records an individual swara singing attempt for the given run.
    Validates ownership, swara sequence position, attempt numbering, and telemetry.
    Stores the attempt and returns its score, feedback, and progression validity.
    """
    run = PracticeRun.query.get_or_404(run_id)
    session = run.session
    if session.student_id != current_user.id:
        return jsonify({'error': 'Unauthorized access to this practice run.'}), 403

    lesson = session.lesson
    expected_swaras = _parse_expected_swara_sequence(lesson.expected_swara_sequence)
    if not expected_swaras:
        return jsonify({'error': 'Lesson does not have an expected swara sequence.'}), 400

    payload = request.get_json(silent=True)
    if not payload or not isinstance(payload, dict):
        return jsonify({'error': 'Invalid or missing JSON payload.'}), 400

    swara_index = payload.get('swara_index')
    if isinstance(swara_index, bool) or not isinstance(swara_index, int) or swara_index < 0 or swara_index >= len(expected_swaras):
        return jsonify({'error': f"Invalid swara_index. Must be an integer between 0 and {len(expected_swaras) - 1}."}), 400

    target_swara = expected_swaras[swara_index]

    # Check existing attempts for this swara position within this run
    existing_attempts = SwaraAttempt.query.filter_by(run_id=run.id, swara_index=swara_index).all()
    already_progressed = any(
        a.accuracy_score is not None and a.accuracy_score > 0 and
        a.stability_score is not None and a.stability_score > 0 and
        a.feedback_label not in ('wrong_note', 'incomplete_hold')
        for a in existing_attempts
    )

    # Automatically increment attempt_number per swara position
    current_attempt_count = len(existing_attempts) + 1

    try:
        # Evaluate attempt using pure evaluator service
        evaluation = evaluate_swara_attempt(payload, target_swara, attempt_count=current_attempt_count)
    except ValueError as ve:
        return jsonify({'error': str(ve)}), 400
    except Exception as e:
        current_app.logger.exception(f"Unexpected error in swara evaluation: {e}")
        return jsonify({'error': 'Failed to evaluate attempt telemetry.'}), 400

    try:
        # Create and persist SwaraAttempt record
        swara_attempt = SwaraAttempt(
            run_id=run.id,
            swara_index=swara_index,
            expected_swara=target_swara,
            detected_swara=evaluation['detected_swara'],
            attempt_number=current_attempt_count,
            mean_cents_deviation=evaluation['mean_cents_deviation'],
            cents_std_dev=evaluation['cents_std_dev'],
            duration_ms=evaluation['duration_ms'],
            accuracy_score=evaluation['accuracy_score'],
            stability_score=evaluation['stability_score'],
            composite_score=evaluation['composite_score'],
            feedback_label=evaluation['feedback_label']
        )
        db.session.add(swara_attempt)

        # Update run completed_swaras_count if this attempt is progression-valid and position wasn't previously completed
        if evaluation['is_progression_valid'] and not already_progressed:
            # Completed positions count is based on unique completed swara indices
            run.completed_swaras_count = max(run.completed_swaras_count, swara_index + 1)
            session.completed_swaras_count = max(session.completed_swaras_count, run.completed_swaras_count)

        db.session.commit()

        return jsonify({
            'status': 'success',
            'attempt': {
                'id': swara_attempt.id,
                'run_id': swara_attempt.run_id,
                'swara_index': swara_attempt.swara_index,
                'expected_swara': swara_attempt.expected_swara,
                'detected_swara': swara_attempt.detected_swara,
                'attempt_number': swara_attempt.attempt_number,
                'mean_cents_deviation': swara_attempt.mean_cents_deviation,
                'cents_std_dev': swara_attempt.cents_std_dev,
                'duration_ms': swara_attempt.duration_ms,
                'accuracy_score': swara_attempt.accuracy_score,
                'stability_score': swara_attempt.stability_score,
                'composite_score': swara_attempt.composite_score,
                'final_score': evaluation['final_score'],
                'feedback_label': swara_attempt.feedback_label,
                'is_progression_valid': evaluation['is_progression_valid']
            }
        }), 201
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception(f"Error persisting swara attempt: {e}")
        return jsonify({'error': 'Failed to save swara attempt.'}), 500


@dashboard_bp.route('/student/practice-runs/<int:run_id>/complete', methods=['POST'])
@login_required
@role_required('student')
def complete_practice_run(run_id):
    """
    Completes and evaluates a PracticeRun.
    Calculates final run scores using evaluate_run(), updates session aggregates,
    and supports partial runs without false completion flags.
    """
    run = PracticeRun.query.get_or_404(run_id)
    session = run.session
    if session.student_id != current_user.id:
        return jsonify({'error': 'Unauthorized access to this practice run.'}), 403

    lesson = session.lesson
    expected_swaras = _parse_expected_swara_sequence(lesson.expected_swara_sequence)
    total_expected = len(expected_swaras)
    if total_expected <= 0:
        total_expected = run.total_expected_swaras or 0

    try:
        # Retrieve all recorded attempts for this run, ordered by swara_index and attempt_number
        all_attempts = SwaraAttempt.query.filter_by(run_id=run.id).order_by(
            SwaraAttempt.swara_index.asc(),
            SwaraAttempt.attempt_number.asc()
        ).all()

        # Group attempts by swara_index
        attempts_by_index = {}
        for a in all_attempts:
            attempts_by_index.setdefault(a.swara_index, []).append(a)

        # For each swara position, identify the final progression-valid attempt (if any)
        # and compute its retry-adjusted score
        swara_final_scores = []
        valid_deviations = []
        valid_stabilities = []
        completed_positions = 0

        for idx in range(total_expected):
            pos_attempts = attempts_by_index.get(idx, [])
            if not pos_attempts:
                swara_final_scores.append(0.0)
                continue

            # Look for the last progression-valid attempt
            valid_attempt = None
            for att in reversed(pos_attempts):
                is_valid = (
                    att.accuracy_score is not None and att.accuracy_score > 0 and
                    att.stability_score is not None and att.stability_score > 0 and
                    att.feedback_label not in ('wrong_note', 'incomplete_hold') and
                    att.duration_ms >= 550.0 and
                    abs(att.mean_cents_deviation or 999.0) < 50.0 and
                    (att.cents_std_dev or 999.0) <= 35.0
                )
                if is_valid:
                    valid_attempt = att
                    break

            if valid_attempt:
                completed_positions += 1
                from app.services.practice_evaluator import calculate_retry_factor
                rf = calculate_retry_factor(len(pos_attempts))
                score = (valid_attempt.composite_score or 0.0) * rf
                swara_final_scores.append(round(score, 2))
                if valid_attempt.mean_cents_deviation is not None:
                    valid_deviations.append(abs(valid_attempt.mean_cents_deviation))
                if valid_attempt.stability_score is not None:
                    valid_stabilities.append(valid_attempt.stability_score)
            else:
                swara_final_scores.append(0.0)

        # Evaluate the run via pure evaluator service
        run_evaluation = evaluate_run(
            total_expected_swaras=total_expected,
            swara_scores=swara_final_scores,
            completed_swaras_count=completed_positions
        )

        # Update PracticeRun fields
        run.completed_swaras_count = completed_positions
        run.overall_score = run_evaluation['overall_score']
        run.average_cents_deviation = round(sum(valid_deviations) / len(valid_deviations), 2) if valid_deviations else None
        run.average_stability_score = round(sum(valid_stabilities) / len(valid_stabilities), 2) if valid_stabilities else None

        # Update parent PracticeSession aggregates across all completed runs
        all_session_runs = PracticeRun.query.filter_by(session_id=session.id).all()
        completed_runs = [r for r in all_session_runs if r.overall_score is not None]

        session.completed_swaras_count = max(
            [r.completed_swaras_count for r in all_session_runs] + [0]
        )
        if completed_runs:
            session.overall_score = round(
                max(r.overall_score for r in completed_runs), 2
            )
            valid_run_devs = [r.average_cents_deviation for r in completed_runs if r.average_cents_deviation is not None]
            session.average_cents_deviation = round(sum(valid_run_devs) / len(valid_run_devs), 2) if valid_run_devs else None
            valid_run_stabs = [r.average_stability_score for r in completed_runs if r.average_stability_score is not None]
            session.average_stability_score = round(sum(valid_run_stabs) / len(valid_run_stabs), 2) if valid_run_stabs else None

        db.session.commit()

        return jsonify({
            'status': 'success',
            'run': {
                'id': run.id,
                'run_number': run.run_number,
                'total_expected_swaras': run.total_expected_swaras,
                'completed_swaras_count': run.completed_swaras_count,
                'overall_score': run.overall_score,
                'completed_quality_average': run_evaluation['completed_quality_average'],
                'average_cents_deviation': run.average_cents_deviation,
                'average_stability_score': run.average_stability_score,
                'is_complete': run_evaluation['is_complete']
            },
            'session': {
                'id': session.id,
                'overall_score': session.overall_score,
                'completed_swaras_count': session.completed_swaras_count,
                'total_expected_swaras': session.total_expected_swaras,
                'average_cents_deviation': session.average_cents_deviation,
                'average_stability_score': session.average_stability_score
            }
        }), 200
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception(f"Error completing practice run: {e}")
        return jsonify({'error': 'Failed to complete practice run.'}), 500


@dashboard_bp.route('/student/lessons/<int:lesson_id>/practice-history', methods=['GET'])
@login_required
@role_required('student')
def get_practice_history(lesson_id):
    """
    Returns full practice session, run, and attempt history for the student on this lesson.
    Enforces student ownership and lesson access.
    """
    lesson = Lesson.query.get_or_404(lesson_id)
    teacher_ids = [t.id for t in current_user.teachers]
    if lesson.teacher_id not in teacher_ids:
        return jsonify({'error': 'Unauthorized access to this lesson.'}), 403

    sessions = PracticeSession.query.filter_by(
        lesson_id=lesson.id,
        student_id=current_user.id
    ).order_by(PracticeSession.created_at.desc()).all()

    history = []
    for s in sessions:
        runs_data = []
        for r in sorted(s.runs, key=lambda x: x.run_number):
            attempts_data = []
            for a in sorted(r.swara_attempts, key=lambda x: (x.swara_index, x.attempt_number)):
                attempts_data.append({
                    'id': a.id,
                    'swara_index': a.swara_index,
                    'expected_swara': a.expected_swara,
                    'detected_swara': a.detected_swara,
                    'attempt_number': a.attempt_number,
                    'mean_cents_deviation': a.mean_cents_deviation,
                    'cents_std_dev': a.cents_std_dev,
                    'duration_ms': a.duration_ms,
                    'accuracy_score': a.accuracy_score,
                    'stability_score': a.stability_score,
                    'composite_score': a.composite_score,
                    'feedback_label': a.feedback_label,
                    'created_at': a.created_at.isoformat() if a.created_at else None
                })

            runs_data.append({
                'id': r.id,
                'run_number': r.run_number,
                'total_expected_swaras': r.total_expected_swaras,
                'completed_swaras_count': r.completed_swaras_count,
                'overall_score': r.overall_score,
                'average_cents_deviation': r.average_cents_deviation,
                'average_stability_score': r.average_stability_score,
                'created_at': r.created_at.isoformat() if r.created_at else None,
                'attempts': attempts_data
            })

        history.append({
            'id': s.id,
            'lesson_id': s.lesson_id,
            'session_mode': s.session_mode,
            'total_expected_swaras': s.total_expected_swaras,
            'completed_swaras_count': s.completed_swaras_count,
            'overall_score': s.overall_score,
            'average_cents_deviation': s.average_cents_deviation,
            'average_stability_score': s.average_stability_score,
            'created_at': s.created_at.isoformat() if s.created_at else None,
            'runs': runs_data
        })

    return jsonify({
        'status': 'success',
        'lesson_id': lesson.id,
        'sessions': history
    }), 200
