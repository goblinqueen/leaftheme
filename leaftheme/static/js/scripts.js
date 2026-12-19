/*!
* Start Bootstrap - Simple Sidebar v6.0.6 (https://startbootstrap.com/template/simple-sidebar)
* Copyright 2013-2023 Start Bootstrap
* Licensed under MIT (https://github.com/StartBootstrap/startbootstrap-simple-sidebar/blob/master/LICENSE)
*/
// 
// Scripts
// 

window.addEventListener('DOMContentLoaded', event => {

    // Toggle the side navigation
    const sidebarToggle = document.body.querySelector('#sidebarToggle');
    if (sidebarToggle) {
        // Uncomment Below to persist sidebar toggle between refreshes
        // if (localStorage.getItem('sb|sidebar-toggle') === 'true') {
        //     document.body.classList.toggle('sb-sidenav-toggled');
        // }
        sidebarToggle.addEventListener('click', event => {
            event.preventDefault();
            document.body.classList.toggle('sb-sidenav-toggled');
            localStorage.setItem('sb|sidebar-toggle', document.body.classList.contains('sb-sidenav-toggled'));
        });
    }

    // Colour theme: kept in this browser, applied by base.html on every page
    const colourSelect = document.querySelector('#colour-select');
    if (colourSelect) {
        colourSelect.value = document.documentElement.dataset.theme || '';
        if (colourSelect.selectedIndex < 0) colourSelect.value = '';  // a theme that no longer exists
        colourSelect.addEventListener('change', () => {
            document.documentElement.dataset.theme = colourSelect.value;
            try { localStorage.setItem('lt_colours', colourSelect.value); } catch (e) {}
            document.dispatchEvent(new Event('colourschange'));
        });
    }

});
