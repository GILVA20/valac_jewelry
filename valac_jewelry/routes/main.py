# valac_jewelry/routes/main.py

from flask import Blueprint, render_template, current_app

main_bp = Blueprint('main', __name__)

@main_bp.route('/')
def home():
    supabase = current_app.supabase
    # Destacados primero, luego por precio desc
    response = (supabase.table("products")
        .select("id, nombre, descripcion, precio, descuento_pct, precio_descuento, tipo_producto, genero, tipo_oro, imagen, stock_total, destacado")
        .eq("activo", True)
        .gt("stock_total", 0)
        .order("destacado", desc=True)
        .order("precio", desc=True)
        .limit(3)
        .execute())
    products = response.data if response.data else []
    return render_template('home.html', products=products)

def collection_redirect():
    from flask import redirect, url_for
    return redirect(url_for("collection.collection_home"), code=302)

@main_bp.route('/about')
def about():
    return render_template('about.html')

@main_bp.route('/privacidad')
def privacidad():
    return render_template('privacidad.html')

@main_bp.route('/contact')
def contact():
    return render_template('contact.html')
